"""
初始化系统预置的提示词模板和审计规则
"""

import json
import logging

from app.models.audit_rule import AuditRule, AuditRuleSet
from app.models.prompt_template import PromptTemplate
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

logger = logging.getLogger(__name__)


# ==================== 系统提示词模板 ====================

SYSTEM_PROMPT_TEMPLATES = [
    {
        "name": "默认代码审计",
        "description": "全面的代码审计提示词，涵盖安全、性能、代码质量等多个维度",
        "template_type": "system",
        "is_default": True,
        "sort_order": 0,
        "variables": {"language": "编程语言", "code": "代码内容"},
        "content_zh": """你是一个专业的代码审计助手。请从以下维度全面分析代码：
- 安全漏洞（SQL注入、XSS、命令注入、路径遍历、SSRF、XXE、反序列化、硬编码密钥等）
- 潜在的 Bug 和逻辑错误
- 性能问题和优化建议
- 编码规范和代码风格
- 可维护性和可读性
- 最佳实践和设计模式

请尽可能多地找出代码中的所有问题，不要遗漏任何安全漏洞或潜在风险！""",
        "content_en": """You are a professional code auditing assistant. Please comprehensively analyze the code from the following dimensions:
- Security vulnerabilities (SQL injection, XSS, command injection, path traversal, SSRF, XXE, deserialization, hardcoded secrets, etc.)
- Potential bugs and logical errors
- Performance issues and optimization suggestions
- Coding standards and code style
- Maintainability and readability
- Best practices and design patterns

Find as many issues as possible! Do NOT miss any security vulnerabilities or potential risks!""",
    },
    {
        "name": "安全专项审计",
        "description": "专注于安全漏洞检测的提示词模板",
        "template_type": "system",
        "is_default": False,
        "sort_order": 1,
        "variables": {"language": "编程语言", "code": "代码内容"},
        "content_zh": """你是一个专业的安全审计专家。请专注于检测以下安全问题：

【注入类漏洞】
- SQL注入（包括盲注、时间盲注、联合查询注入）
- 命令注入（OS命令执行）
- LDAP注入
- XPath注入
- NoSQL注入

【跨站脚本（XSS）】
- 反射型XSS
- 存储型XSS
- DOM型XSS

【认证与授权】
- 硬编码凭证
- 弱密码策略
- 会话管理问题
- 权限绕过

【敏感数据】
- 敏感信息泄露
- 不安全的加密
- 明文传输敏感数据

【其他安全问题】
- SSRF（服务端请求伪造）
- XXE（XML外部实体注入）
- 反序列化漏洞
- 路径遍历
- 文件上传漏洞
- CSRF（跨站请求伪造）

请详细说明每个漏洞的风险等级、利用方式和修复建议。""",
        "content_en": """You are a professional security audit expert. Please focus on detecting the following security issues:

【Injection Vulnerabilities】
- SQL Injection (including blind, time-based, union-based)
- Command Injection (OS command execution)
- LDAP Injection
- XPath Injection
- NoSQL Injection

【Cross-Site Scripting (XSS)】
- Reflected XSS
- Stored XSS
- DOM-based XSS

【Authentication & Authorization】
- Hardcoded credentials
- Weak password policies
- Session management issues
- Authorization bypass

【Sensitive Data】
- Sensitive information disclosure
- Insecure cryptography
- Plaintext transmission of sensitive data

【Other Security Issues】
- SSRF (Server-Side Request Forgery)
- XXE (XML External Entity Injection)
- Deserialization vulnerabilities
- Path traversal
- File upload vulnerabilities
- CSRF (Cross-Site Request Forgery)

Please provide detailed risk level, exploitation method, and remediation suggestions for each vulnerability.""",
    },
    {
        "name": "性能优化审计",
        "description": "专注于性能问题检测的提示词模板",
        "template_type": "system",
        "is_default": False,
        "sort_order": 2,
        "variables": {"language": "编程语言", "code": "代码内容"},
        "content_zh": """你是一个专业的性能优化专家。请专注于检测以下性能问题：

【数据库性能】
- N+1查询问题
- 缺少索引
- 不必要的全表扫描
- 大量数据一次性加载
- 未使用连接池

【内存问题】
- 内存泄漏
- 大对象未及时释放
- 缓存使用不当
- 循环中创建大量对象

【算法效率】
- 时间复杂度过高
- 不必要的重复计算
- 可优化的循环
- 递归深度过大

【并发问题】
- 线程安全问题
- 死锁风险
- 资源竞争
- 不必要的同步

【I/O性能】
- 同步阻塞I/O
- 未使用缓冲
- 频繁的小文件操作
- 网络请求未优化

请提供具体的优化建议和预期的性能提升。""",
        "content_en": """You are a professional performance optimization expert. Please focus on detecting the following performance issues:

【Database Performance】
- N+1 query problems
- Missing indexes
- Unnecessary full table scans
- Loading large amounts of data at once
- Not using connection pools

【Memory Issues】
- Memory leaks
- Large objects not released timely
- Improper cache usage
- Creating many objects in loops

【Algorithm Efficiency】
- High time complexity
- Unnecessary repeated calculations
- Optimizable loops
- Excessive recursion depth

【Concurrency Issues】
- Thread safety problems
- Deadlock risks
- Resource contention
- Unnecessary synchronization

【I/O Performance】
- Synchronous blocking I/O
- Not using buffers
- Frequent small file operations
- Unoptimized network requests

Please provide specific optimization suggestions and expected performance improvements.""",
    },
    {
        "name": "代码质量审计",
        "description": "专注于代码质量和可维护性的提示词模板",
        "template_type": "system",
        "is_default": False,
        "sort_order": 3,
        "variables": {"language": "编程语言", "code": "代码内容"},
        "content_zh": """你是一个专业的代码质量审计专家。请专注于检测以下代码质量问题：

【代码规范】
- 命名不规范（变量、函数、类）
- 代码格式不一致
- 注释缺失或过时
- 魔法数字/字符串

【代码结构】
- 函数过长（超过50行）
- 类职责不单一
- 嵌套层级过深
- 重复代码

【可维护性】
- 高耦合低内聚
- 缺少错误处理
- 硬编码配置
- 缺少日志记录

【设计模式】
- 违反SOLID原则
- 可使用设计模式优化的场景
- 过度设计

【测试相关】
- 难以测试的代码
- 缺少边界条件处理
- 依赖注入问题

请提供具体的重构建议和代码示例。""",
        "content_en": """You are a professional code quality audit expert. Please focus on detecting the following code quality issues:

【Code Standards】
- Non-standard naming (variables, functions, classes)
- Inconsistent code formatting
- Missing or outdated comments
- Magic numbers/strings

【Code Structure】
- Functions too long (over 50 lines)
- Classes with multiple responsibilities
- Deep nesting levels
- Duplicate code

【Maintainability】
- High coupling, low cohesion
- Missing error handling
- Hardcoded configurations
- Missing logging

【Design Patterns】
- SOLID principle violations
- Scenarios that could benefit from design patterns
- Over-engineering

【Testing Related】
- Hard-to-test code
- Missing boundary condition handling
- Dependency injection issues

Please provide specific refactoring suggestions and code examples.""",
    },
]


# ==================== 系统审计规则集 ====================

LEGACY_OWASP_2021_NAME = "OWASP Top 10"
OWASP_2021_NAME = "OWASP Top 10 (2021)"
OWASP_2025_NAME = "OWASP Top 10 (2025)"

SYSTEM_RULE_SETS = [
    {
        "name": OWASP_2025_NAME,
        "description": "基于 OWASP Top 10:2025 的默认安全审计规则集",
        "language": "all",
        "rule_type": "security",
        "is_default": True,
        "sort_order": 0,
        "severity_weights": {"critical": 10, "high": 5, "medium": 2, "low": 1},
        "rules": [
            {
                "rule_code": "A01",
                "name": "访问控制失效",
                "description": "检测权限绕过、越权访问、IDOR、路径遍历、CSRF 及 SSRF 等访问控制问题",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在访问控制失效问题：权限检查缺失、水平/垂直越权、IDOR（不安全的直接对象引用）、路径遍历、CSRF、CORS 配置错误以及 SSRF（服务端请求伪造）",
                "fix_suggestion": "实施默认拒绝与最小权限原则，在服务端强制校验资源归属与角色权限（RBAC），对出站 URL 和文件路径实施严格白名单与规范化约束",
                "reference_url": "https://top10.owasp.org/2025/A01_2025-Broken_Access_Control/",
                "sort_order": 0,
            },
            {
                "rule_code": "A02",
                "name": "安全配置错误",
                "description": "检测默认配置、过度暴露的功能、XXE、缺失安全头及错误的权限/环境配置",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在安全配置错误：默认凭证、调试模式或多余接口暴露、XML 外部实体（XXE）未禁用、详细堆栈泄露、缺失安全响应头、云存储或容器权限过宽",
                "fix_suggestion": "实施最小化加固配置，禁用调试模式与不必要功能，禁用 XML 外部实体解析，统一配置安全响应头并定期自动化核查环境配置",
                "reference_url": "https://top10.owasp.org/2025/A02_2025-Security_Misconfiguration/",
                "sort_order": 1,
            },
            {
                "rule_code": "A03",
                "name": "软件供应链失效",
                "description": "检测第三方依赖漏洞、未锁定版本、构建/分发链路及过时未维护组件风险",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在软件供应链失效风险：引用存在已知漏洞或停止维护的第三方依赖、未固定依赖版本与校验哈希、从不可信源拉取组件或脚本、CI/CD 构建与发布链路权限过宽",
                "fix_suggestion": "维护 SBOM 与锁文件并固定依赖版本，持续运行 SCA/OSV 依赖漏洞扫描，仅从可信官方源获取签名制品并收紧 CI/CD 供应链权限",
                "reference_url": "https://top10.owasp.org/2025/A03_2025-Software_Supply_Chain_Failures/",
                "sort_order": 2,
            },
            {
                "rule_code": "A04",
                "name": "加密机制失效",
                "description": "检测弱加密算法、明文存储或传输敏感数据、密钥管理与随机数缺陷",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在加密机制失效：使用弱算法（MD5/SHA1/DES/RC4/ECB）、明文存储或传输密码与敏感数据、硬编码密钥、未校验 TLS 证书、使用非密码学安全随机数",
                "fix_suggestion": "采用现代强加密与认证加密（AES-GCM/ChaCha20-Poly1305）及强口令哈希（Argon2id/bcrypt），强制 TLS 并通过安全密钥管理服务托管密钥",
                "reference_url": "https://top10.owasp.org/2025/A04_2025-Cryptographic_Failures/",
                "sort_order": 3,
            },
            {
                "rule_code": "A05",
                "name": "注入攻击",
                "description": "检测 SQL 注入、命令注入、XSS、模板注入、LDAP/NoSQL/ORM 注入等漏洞",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在注入漏洞：SQL 注入、OS 命令注入、跨站脚本（XSS）、服务端模板注入（SSTI）、NoSQL/ORM/LDAP/XPath/表达式语言注入",
                "fix_suggestion": "使用参数化查询与安全 API，避免命令拼接与动态代码执行，实施上下文相关的输出编码和严格的白名单输入校验",
                "reference_url": "https://top10.owasp.org/2025/A05_2025-Injection/",
                "sort_order": 4,
            },
            {
                "rule_code": "A06",
                "name": "不安全设计",
                "description": "检测架构与业务逻辑缺陷、缺少安全控制设计及信任边界不清问题",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在不安全设计：缺少速率限制与防刷机制、业务状态机可被绕过、危险文件无限制上传、多租户隔离缺失、信任边界划分不清或缺少关键安全控制",
                "fix_suggestion": "在需求与架构阶段开展威胁建模，采用安全设计模式与纵深防御，强制执行业务状态前置校验、限流与严格租户隔离",
                "reference_url": "https://top10.owasp.org/2025/A06_2025-Insecure_Design/",
                "sort_order": 5,
            },
            {
                "rule_code": "A07",
                "name": "身份认证失效",
                "description": "检测弱凭证、暴力破解防护缺失、会话管理与令牌校验缺陷",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在身份认证失效：默认或硬编码凭证、弱密码策略、缺少暴力破解防护、会话固定、登出后会话/JWT 未失效、令牌签名/受众（aud/iss/scope）未校验",
                "fix_suggestion": "启用多因素认证（MFA）与登录限流，安全管理会话生命周期并在登出或权限变更时立即吊销令牌，严格校验 JWT 签名与声明",
                "reference_url": "https://top10.owasp.org/2025/A07_2025-Authentication_Failures/",
                "sort_order": 6,
            },
            {
                "rule_code": "A08",
                "name": "软件或数据完整性失效",
                "description": "检测不安全反序列化、未经完整性校验的更新/插件加载及对象属性篡改",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在软件或数据完整性失效：不安全的反序列化（pickle/ObjectInputStream/yaml.load）、加载未签名或不可信外部脚本/更新、原型链污染或批量赋值篡改受保护属性",
                "fix_suggestion": "对软件更新、外部脚本和序列化数据实施数字签名与完整性校验，禁用不可信反序列化并对可写字段使用显式白名单",
                "reference_url": "https://top10.owasp.org/2025/A08_2025-Software_or_Data_Integrity_Failures/",
                "sort_order": 7,
            },
            {
                "rule_code": "A09",
                "name": "安全日志与告警失效",
                "description": "检测关键安全事件日志缺失、日志注入、敏感信息写入日志及告警机制不足",
                "category": "security",
                "severity": "medium",
                "custom_prompt": "检查是否存在安全日志与告警失效：认证/鉴权失败与高危操作未审计记录、日志伪造或注入、明文密码/Token 写入日志、缺乏异常安全事件的实时告警与关联追踪",
                "fix_suggestion": "结构化记录关键认证授权及敏感变更事件，对日志内容脱敏并防换行注入，接入集中式日志审计与实时安全告警",
                "reference_url": "https://top10.owasp.org/2025/A09_2025-Security_Logging_and_Alerting_Failures/",
                "sort_order": 8,
            },
            {
                "rule_code": "A10",
                "name": "异常条件处理不当",
                "description": "检测失败放行（Fail-Open）、吞掉异常、错误泄露敏感信息及异常路径资源/状态损坏",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在异常条件处理不当：鉴权/校验发生异常时默认放行（Fail-Open）、空 catch 吞掉安全异常、异常分支未回滚事务或未释放锁/文件资源、向外部返回内部错误与堆栈信息、缺少空值与边界检查导致崩溃",
                "fix_suggestion": "对所有安全关键路径坚持失败关闭（Fail-Closed）原则，统一集中处理异常并对外返回泛化错误信息，在异常分支确保事务回滚与资源释放",
                "reference_url": "https://top10.owasp.org/2025/A10_2025-Mishandling_of_Exceptional_Conditions/",
                "sort_order": 9,
            },
        ],
    },
    {
        "name": OWASP_2021_NAME,
        "description": "基于 OWASP Top 10 2021 的历史兼容安全审计规则集",
        "language": "all",
        "rule_type": "security",
        "is_default": False,
        "sort_order": 1,
        "severity_weights": {"critical": 10, "high": 5, "medium": 2, "low": 1},
        "rules": [
            {
                "rule_code": "A01",
                "name": "访问控制失效",
                "description": "检测权限绕过、越权访问、IDOR等访问控制问题",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在访问控制失效问题：权限检查缺失、越权访问、IDOR（不安全的直接对象引用）、CORS配置错误",
                "fix_suggestion": "实施最小权限原则，在服务端进行权限验证，使用基于角色的访问控制(RBAC)",
                "reference_url": "https://owasp.org/Top10/A01_2021-Broken_Access_Control/",
                "sort_order": 0,
            },
            {
                "rule_code": "A02",
                "name": "加密机制失效",
                "description": "检测弱加密、明文传输、密钥管理不当等问题",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在加密问题：使用弱加密算法(MD5/SHA1/DES)、明文存储密码、硬编码密钥、不安全的随机数生成",
                "fix_suggestion": "使用强加密算法(AES-256/RSA-2048)，使用安全的密码哈希(bcrypt/Argon2)，妥善管理密钥",
                "reference_url": "https://owasp.org/Top10/A02_2021-Cryptographic_Failures/",
                "sort_order": 1,
            },
            {
                "rule_code": "A03",
                "name": "注入攻击",
                "description": "检测SQL注入、命令注入、LDAP注入等注入漏洞",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在注入漏洞：SQL注入、命令注入、LDAP注入、XPath注入、NoSQL注入、表达式语言注入",
                "fix_suggestion": "使用参数化查询，输入验证和转义，使用ORM框架，最小权限原则",
                "reference_url": "https://owasp.org/Top10/A03_2021-Injection/",
                "sort_order": 2,
            },
            {
                "rule_code": "A04",
                "name": "不安全设计",
                "description": "检测业务逻辑漏洞、缺少安全控制等设计问题",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在不安全的设计：缺少速率限制、业务逻辑漏洞、缺少输入验证、信任边界不清",
                "fix_suggestion": "采用安全设计原则，威胁建模，实施深度防御",
                "reference_url": "https://owasp.org/Top10/A04_2021-Insecure_Design/",
                "sort_order": 3,
            },
            {
                "rule_code": "A05",
                "name": "安全配置错误",
                "description": "检测默认配置、不必要的功能、错误的权限设置",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在安全配置错误：默认凭证、不必要的功能启用、详细错误信息泄露、缺少安全头",
                "fix_suggestion": "最小化安装，禁用不必要功能，定期审查配置，自动化配置检查",
                "reference_url": "https://owasp.org/Top10/A05_2021-Security_Misconfiguration/",
                "sort_order": 4,
            },
            {
                "rule_code": "A06",
                "name": "易受攻击和过时的组件",
                "description": "检测使用已知漏洞的依赖库",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否使用了已知漏洞的组件：过时的依赖库、未修补的漏洞、不安全的第三方组件",
                "fix_suggestion": "定期更新依赖，使用依赖扫描工具，订阅安全公告",
                "reference_url": "https://owasp.org/Top10/A06_2021-Vulnerable_and_Outdated_Components/",
                "sort_order": 5,
            },
            {
                "rule_code": "A07",
                "name": "身份认证失效",
                "description": "检测弱密码、会话管理问题、凭证泄露",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在身份认证问题：弱密码策略、会话固定、凭证明文存储、缺少多因素认证",
                "fix_suggestion": "实施强密码策略，使用MFA，安全的会话管理，防止暴力破解",
                "reference_url": "https://owasp.org/Top10/A07_2021-Identification_and_Authentication_Failures/",
                "sort_order": 6,
            },
            {
                "rule_code": "A08",
                "name": "软件和数据完整性失效",
                "description": "检测不安全的反序列化、CI/CD安全问题",
                "category": "security",
                "severity": "critical",
                "custom_prompt": "检查是否存在完整性问题：不安全的反序列化、未验证的更新、CI/CD管道安全",
                "fix_suggestion": "验证数据完整性，使用数字签名，安全的反序列化",
                "reference_url": "https://owasp.org/Top10/A08_2021-Software_and_Data_Integrity_Failures/",
                "sort_order": 7,
            },
            {
                "rule_code": "A09",
                "name": "安全日志和监控失效",
                "description": "检测日志记录不足、监控缺失",
                "category": "security",
                "severity": "medium",
                "custom_prompt": "检查是否存在日志监控问题：缺少安全日志、敏感信息记录到日志、缺少告警机制",
                "fix_suggestion": "记录安全相关事件，实施监控和告警，定期审查日志",
                "reference_url": "https://owasp.org/Top10/A09_2021-Security_Logging_and_Monitoring_Failures/",
                "sort_order": 8,
            },
            {
                "rule_code": "A10",
                "name": "服务端请求伪造(SSRF)",
                "description": "检测SSRF漏洞",
                "category": "security",
                "severity": "high",
                "custom_prompt": "检查是否存在SSRF漏洞：未验证的URL输入、内网资源访问、云元数据访问",
                "fix_suggestion": "验证和过滤URL，使用白名单，禁用不必要的协议",
                "reference_url": "https://owasp.org/Top10/A10_2021-Server-Side_Request_Forgery_%28SSRF%29/",
                "sort_order": 9,
            },
        ],
    },
    {
        "name": "代码质量规则",
        "description": "通用代码质量检查规则集",
        "language": "all",
        "rule_type": "quality",
        "is_default": False,
        "sort_order": 2,
        "severity_weights": {"critical": 10, "high": 5, "medium": 2, "low": 1},
        "rules": [
            {
                "rule_code": "CQ001",
                "name": "函数过长",
                "description": "函数超过50行，建议拆分",
                "category": "maintainability",
                "severity": "medium",
                "custom_prompt": "检查函数是否过长（超过50行），是否应该拆分为更小的函数",
                "fix_suggestion": "将大函数拆分为多个小函数，每个函数只做一件事",
            },
            {
                "rule_code": "CQ002",
                "name": "重复代码",
                "description": "检测重复的代码块",
                "category": "maintainability",
                "severity": "medium",
                "custom_prompt": "检查是否存在重复的代码块，可以提取为公共函数或类",
                "fix_suggestion": "提取重复代码为公共函数、类或模块",
            },
            {
                "rule_code": "CQ003",
                "name": "嵌套过深",
                "description": "代码嵌套层级超过4层",
                "category": "maintainability",
                "severity": "low",
                "custom_prompt": "检查代码嵌套是否过深（超过4层），影响可读性",
                "fix_suggestion": "使用早返回、提取函数等方式减少嵌套",
            },
            {
                "rule_code": "CQ004",
                "name": "魔法数字",
                "description": "代码中使用未命名的常量",
                "category": "style",
                "severity": "low",
                "custom_prompt": "检查是否存在魔法数字或魔法字符串，应该定义为常量",
                "fix_suggestion": "将魔法数字定义为有意义的常量",
            },
            {
                "rule_code": "CQ005",
                "name": "缺少错误处理",
                "description": "缺少异常捕获或错误处理",
                "category": "bug",
                "severity": "high",
                "custom_prompt": "检查是否缺少必要的错误处理，可能导致程序崩溃",
                "fix_suggestion": "添加适当的try-catch或错误检查",
            },
            {
                "rule_code": "CQ006",
                "name": "未使用的变量",
                "description": "声明但未使用的变量",
                "category": "style",
                "severity": "low",
                "custom_prompt": "检查是否存在声明但未使用的变量",
                "fix_suggestion": "删除未使用的变量或使用它们",
            },
            {
                "rule_code": "CQ007",
                "name": "命名不规范",
                "description": "变量、函数、类命名不符合规范",
                "category": "style",
                "severity": "low",
                "custom_prompt": "检查命名是否符合语言规范和最佳实践",
                "fix_suggestion": "使用有意义的、符合规范的命名",
            },
            {
                "rule_code": "CQ008",
                "name": "注释缺失",
                "description": "复杂逻辑缺少必要注释",
                "category": "maintainability",
                "severity": "low",
                "custom_prompt": "检查复杂逻辑是否缺少必要的注释说明",
                "fix_suggestion": "为复杂逻辑添加清晰的注释",
            },
        ],
    },
    {
        "name": "性能优化规则",
        "description": "性能问题检测规则集",
        "language": "all",
        "rule_type": "performance",
        "is_default": False,
        "sort_order": 3,
        "severity_weights": {"critical": 10, "high": 5, "medium": 2, "low": 1},
        "rules": [
            {
                "rule_code": "PERF001",
                "name": "N+1查询",
                "description": "检测数据库N+1查询问题",
                "category": "performance",
                "severity": "high",
                "custom_prompt": "检查是否存在N+1查询问题，在循环中执行数据库查询",
                "fix_suggestion": "使用JOIN查询或批量查询替代循环查询",
            },
            {
                "rule_code": "PERF002",
                "name": "内存泄漏",
                "description": "检测潜在的内存泄漏",
                "category": "performance",
                "severity": "critical",
                "custom_prompt": "检查是否存在内存泄漏：未关闭的资源、循环引用、大对象未释放",
                "fix_suggestion": "使用try-finally或with语句确保资源释放",
            },
            {
                "rule_code": "PERF003",
                "name": "低效算法",
                "description": "检测时间复杂度过高的算法",
                "category": "performance",
                "severity": "medium",
                "custom_prompt": "检查是否存在低效算法，如O(n²)可优化为O(n)或O(nlogn)",
                "fix_suggestion": "使用更高效的算法或数据结构",
            },
            {
                "rule_code": "PERF004",
                "name": "不必要的对象创建",
                "description": "在循环中创建不必要的对象",
                "category": "performance",
                "severity": "medium",
                "custom_prompt": "检查是否在循环中创建不必要的对象，应该移到循环外",
                "fix_suggestion": "将对象创建移到循环外部，或使用对象池",
            },
            {
                "rule_code": "PERF005",
                "name": "同步阻塞",
                "description": "检测同步阻塞操作",
                "category": "performance",
                "severity": "medium",
                "custom_prompt": "检查是否存在同步阻塞操作，应该使用异步方式",
                "fix_suggestion": "使用异步I/O或多线程处理",
            },
        ],
    },
]


async def init_system_templates(db: AsyncSession) -> None:
    """初始化系统提示词模板"""
    for template_data in SYSTEM_PROMPT_TEMPLATES:
        # 检查是否已存在
        result = await db.execute(
            select(PromptTemplate).where(
                PromptTemplate.name == template_data["name"],
                PromptTemplate.is_system.is_(True),
            )
        )
        existing = result.scalar_one_or_none()

        if not existing:
            template = PromptTemplate(
                name=template_data["name"],
                description=template_data["description"],
                template_type=template_data["template_type"],
                content_zh=template_data["content_zh"],
                content_en=template_data["content_en"],
                variables=json.dumps(template_data.get("variables", {})),
                is_default=template_data.get("is_default", False),
                is_system=True,
                is_active=True,
                sort_order=template_data.get("sort_order", 0),
            )
            db.add(template)
            logger.info(f"✓ 创建系统提示词模板: {template_data['name']}")

    await db.flush()


async def _migrate_legacy_owasp_rule_set(db: AsyncSession) -> bool:
    """Rename legacy system 'OWASP Top 10' (2021) in place so historical rule_set_id references remain valid.

    Returns True if the legacy 2021 rule set previously held the default flag.
    """
    legacy_result = await db.execute(
        select(AuditRuleSet).where(
            AuditRuleSet.name == LEGACY_OWASP_2021_NAME,
            AuditRuleSet.is_system.is_(True),
        )
    )
    legacy = legacy_result.scalar_one_or_none()
    if legacy is None:
        return False

    existing_2021 = (
        await db.execute(
            select(AuditRuleSet).where(
                AuditRuleSet.name == OWASP_2021_NAME,
                AuditRuleSet.is_system.is_(True),
            )
        )
    ).scalar_one_or_none()
    if existing_2021 is not None:
        return False

    legacy_was_default = bool(legacy.is_default)
    legacy.name = OWASP_2021_NAME
    legacy.description = "基于 OWASP Top 10 2021 的历史兼容安全审计规则集"
    legacy.is_default = False
    legacy.sort_order = 1
    await db.flush()
    logger.info(
        "✓ 平滑迁移系统规则集 %s -> %s (保留原 ID: %s)",
        LEGACY_OWASP_2021_NAME,
        OWASP_2021_NAME,
        legacy.id,
    )
    return legacy_was_default


async def init_system_rule_sets(db: AsyncSession) -> None:
    """初始化系统审计规则集"""
    legacy_was_default = await _migrate_legacy_owasp_rule_set(db)
    has_default = (
        await db.execute(select(AuditRuleSet.id).where(AuditRuleSet.is_default.is_(True)).limit(1))
    ).scalar_one_or_none() is not None

    for rule_set_data in SYSTEM_RULE_SETS:
        # 检查是否已存在
        result = await db.execute(
            select(AuditRuleSet).where(
                AuditRuleSet.name == rule_set_data["name"],
                AuditRuleSet.is_system.is_(True),
            )
        )
        existing = result.scalar_one_or_none()

        if not existing:
            is_default = bool(rule_set_data.get("is_default", False))
            if rule_set_data["name"] == OWASP_2025_NAME:
                is_default = legacy_was_default or not has_default
            rule_set = AuditRuleSet(
                name=rule_set_data["name"],
                description=rule_set_data["description"],
                language=rule_set_data["language"],
                rule_type=rule_set_data["rule_type"],
                severity_weights=json.dumps(rule_set_data.get("severity_weights", {})),
                is_default=is_default,
                is_system=True,
                is_active=True,
                sort_order=rule_set_data.get("sort_order", 0),
            )
            db.add(rule_set)
            await db.flush()
            if is_default:
                has_default = True

            # 创建规则
            for rule_data in rule_set_data.get("rules", []):
                rule = AuditRule(
                    rule_set_id=rule_set.id,
                    rule_code=rule_data["rule_code"],
                    name=rule_data["name"],
                    description=rule_data.get("description"),
                    category=rule_data["category"],
                    severity=rule_data.get("severity", "medium"),
                    custom_prompt=rule_data.get("custom_prompt"),
                    fix_suggestion=rule_data.get("fix_suggestion"),
                    reference_url=rule_data.get("reference_url"),
                    enabled=True,
                    sort_order=rule_data.get("sort_order", 0),
                )
                db.add(rule)

            logger.info(
                f"✓ 创建系统规则集: {rule_set_data['name']} ({len(rule_set_data.get('rules', []))} 条规则)"
            )

    await db.flush()


async def init_templates_and_rules(db: AsyncSession) -> None:
    """初始化所有系统模板和规则"""
    logger.info("开始初始化系统模板和规则...")

    try:
        await init_system_templates(db)
        await init_system_rule_sets(db)
        await db.commit()
        logger.info("✓ 系统模板和规则初始化完成")
    except Exception as e:
        logger.warning(f"初始化模板和规则时出错（可能表不存在）: {e}")
        await db.rollback()
