import io.joern.dataflowengineoss.language.*
import io.joern.dataflowengineoss.queryengine.EngineContext
import io.joern.joerncli.CpgBasedTool
import io.shiftleft.codepropertygraph.generated.nodes.*
import io.shiftleft.semanticcpg.language.*
import java.util.regex.Pattern
import scala.collection.mutable

@main def exec(): Unit = {
  case class Model(name: String, method: String, owner: String, suffixes: List[String],
                   index: Int, cwe: String) {
    private val methodRegex = Pattern.compile(method)
    private val ownerRegex = Option.when(owner.nonEmpty)(Pattern.compile(owner))

    def matches(short: String, full: String, file: => String): Boolean = {
      def matchName(s: String) = if ($interactive) methodRegex.matcher(s).find()
                                 else methodRegex.matcher(s).matches()
      (matchName(short) || matchName(full)) && ownerRegex.forall { regex =>
        val signature = full.indexOf(short + ":")
        val start = if (signature >= 0) signature else full.lastIndexOf(short)
        val qualified = full.take(start)
        val delimiter = List("::", "->", ".", ":", "#", "/", "\\").find(qualified.endsWith)
        val prefix = delimiter.fold(qualified)(qualified.stripSuffix)
        val dotted = prefix.replace(".py:<module>", "").replace('/', '.')
        List(prefix, dotted, dotted.split("[.:/#>]").lastOption.getOrElse(""))
          .exists(owner => regex.matcher(owner).matches())
      } && (suffixes.isEmpty || suffixes.exists(file.toLowerCase.endsWith))
    }
  }

  val sourceRules = $sources
  val sinkRules = $sinks
  val sanitizerRules = $sanitizers
  given EngineContext = EngineContext()
  val graph = CpgBasedTool.loadFromFile("/work/.joern/cpg.bin")
  try {
    def matchesCall(model: Model, call: Call): Boolean =
      model.matches(call.name, call.methodFullName, call.file.name.headOption.getOrElse(""))
    def calls(model: Model) = graph.call.filter(call => matchesCall(model, call))

    // Joern reserves argument index 0 for the receiver. IRIS counts explicit arguments from 0.
    val origins = mutable.Map.empty[Long, (CfgNode, String)]
    for (model <- sourceRules) {
      calls(model).foreach { call =>
        if (model.index < 0) origins.update(call.id, (call, call.name))
        else call.arguments(model.index + 1).foreach(arg => origins.update(arg.id, (arg, call.name)))
      }
      if (model.index >= 0 || $interactive) {
        graph.method.filter(m => model.matches(m.name, m.fullName, m.filename)).foreach { m =>
          m.parameter.filter(p => if (model.index < 0) p.index > 0 else p.index == model.index + 1)
            .foreach(p => origins.update(p.id, (p, m.name)))
        }
      }
    }
    val source = origins.valuesIterator.map(_._1).toList

    def step(node: AstNode, endpoint: Option[String]): ujson.Obj = {
      val symbol = endpoint.getOrElse(node match {
        case c: Call => c.name
        case p: MethodParameterIn => p.name
        case c: CfgNode => c.method.name
        case _ => node.code
      })
      val line = node.lineNumber.orElse(node match {
        case r: MethodReturn => r.method.lineNumberEnd.orElse(r.method.lineNumber)
        case _ => node.statement.lineNumber
      })
      ujson.Obj("file_path" -> node.file.name.headOption.getOrElse(""),
                "line" -> line.getOrElse(0).toInt,
                "symbol" -> symbol, "code" -> node.code)
    }

    println("__DEEPAUDIT_JOERN_JSON_START__")
    sinkRules.iterator.flatMap { model =>
      val targets = calls(model).flatMap { call =>
        val args = if (model.index < 0) call.argument.filter(_.argumentIndex > 0)
                   else call.arguments(model.index + 1)
        args.map(arg => arg.id -> (arg, call))
      }.toMap
      val sink = targets.valuesIterator.map(_._1)
      val barriers = sanitizerRules.filter(s => s.cwe.isEmpty || s.cwe == model.cwe)
      def sanitized(n: AstNode): Boolean = n match {
        case c: Call => barriers.exists(s => matchesCall(s, c))
        case r: MethodReturn =>
          val m = r.method
          barriers.exists(s => s.matches(m.name, m.fullName, m.filename))
        case _ => false
      }
      sink.reachableByFlows(source).flatMap { path =>
        for {
          end <- path.elements.lastOption
          (_, call) <- targets.get(end.id)
          // A path can revisit this sink through another call site. Its first
          // arrival already proves reachability, before any subsequent sanitizer.
          nodes = path.elements.takeWhile(_.id != end.id) :+ end
          if !nodes.exists(sanitized)
        } yield {
          val first = step(nodes.head, origins.get(nodes.head.id).map(_._2))
          // Keep the argument's evidence and anchor the finding at its actual call.
          // This also represents display(read()) when read() is itself the sink argument.
          val steps = first :: (nodes.tail.map(n => step(n, None)) :+ step(call, Some(call.name)))
          val severity = if ($interactive) "info" else "high"
          ujson.Obj("rule_id" -> model.name, "cwe_id" -> model.cwe, "severity" -> severity,
                    "message" -> ("Taint reaches " + call.name), "steps" -> ujson.Arr.from(steps))
        }
      }
    }.distinct.take($limit).foreach(row => println(ujson.write(row)))
    println("__DEEPAUDIT_JOERN_JSON_END__")
  } finally graph.close()
}
