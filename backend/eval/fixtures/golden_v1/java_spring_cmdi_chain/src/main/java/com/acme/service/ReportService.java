package com.acme.service;

import com.acme.exec.PdfExecutor;
import java.util.Set;

public class ReportService {
    private static final Set<String> TEMPLATES = Set.of("summary", "detailed", "audit");
    private final PdfExecutor executor = new PdfExecutor();

    public String generateReport(String title, String template) throws Exception {
        String safeTemplate = TEMPLATES.contains(template) ? template : "summary";
        String formattedTitle = title == null ? "Untitled" : title.trim();
        return executor.renderHtmlToPdf(formattedTitle, safeTemplate);
    }

    public String getJobStatus(int jobId) {
        return "job-" + jobId + ":ready";
    }
}
