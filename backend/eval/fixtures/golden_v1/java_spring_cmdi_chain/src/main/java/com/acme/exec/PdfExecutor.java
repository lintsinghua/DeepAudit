package com.acme.exec;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;

public class PdfExecutor {
    public String renderHtmlToPdf(String title, String safeTemplate) throws Exception {
        String outputPath = "/tmp/report_" + safeTemplate + ".pdf";
        String cmd = "wkhtmltopdf --title \"" + title + "\" /srv/templates/" + safeTemplate + ".html " + outputPath;
        ProcessBuilder pb = new ProcessBuilder("sh", "-c", cmd);
        pb.redirectErrorStream(true);
        Process process = pb.start();
        try (BufferedReader br = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.UTF_8))) {
            StringBuilder out = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) {
                out.append(line).append('\n');
            }
            process.waitFor();
            return outputPath;
        }
    }
}
