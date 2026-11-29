package com.acme.web;

import com.acme.service.ReportService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReportController {
    private final ReportService reportService;

    public ReportController(ReportService reportService) {
        this.reportService = reportService;
    }

    @GetMapping("/api/reports/export")
    public String exportPdf(@RequestParam("title") String title,
                            @RequestParam("template") String template) throws Exception {
        return reportService.generateReport(title, template);
    }

    @GetMapping("/api/reports/status")
    public String status(@RequestParam("jobId") int jobId) {
        return reportService.getJobStatus(jobId);
    }
}
