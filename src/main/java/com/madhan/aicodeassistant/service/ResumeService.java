package com.madhan.aicodeassistant.service;

import com.lowagie.text.Document;
import com.lowagie.text.Font;
import com.lowagie.text.FontFactory;
import com.lowagie.text.Paragraph;
import com.lowagie.text.pdf.PdfWriter;
import com.madhan.aicodeassistant.ollama.OllamaClient;
import org.springframework.stereotype.Service;

import java.awt.Color;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Map;

/**
 * Resume tab: honest summary helper (never invents skills) and a real
 * PDF made with OpenPDF. 4 simple designs.
 */
@Service
public class ResumeService {

    private final OllamaClient ollama;
    private final ChatService chatService;
    private final WorkspaceService workspace;

    public ResumeService(OllamaClient ollama, ChatService chatService, WorkspaceService workspace) {
        this.ollama = ollama;
        this.chatService = chatService;
        this.workspace = workspace;
    }

    public record ResumeData(String name, String role, String email, String phone, String city,
                             String summary, String skills, String projects, String education,
                             String experience, String links) {
    }

    public record SummaryResult(String summary, String source) {
    }

    private static final Map<String, Color> DESIGNS = Map.of(
            "blue", new Color(0x1A, 0x4F, 0x9C),
            "green", new Color(0x14, 0x6B, 0x3A),
            "dark", new Color(0x22, 0x22, 0x22),
            "purple", new Color(0x5B, 0x2E, 0xA6));

    /** Summary from ONLY the typed details. AI if available, template otherwise. */
    public SummaryResult helpSummary(ResumeData data, String requestedModel) {
        try {
            String model = chatService.resolveModel(requestedModel);
            String reply = ollama.chat(model,
                    "You write honest resume summaries. Use ONLY the details given. "
                            + "Never invent skills, experience, or achievements. "
                            + "Write 3 short lines in simple English. Return only the summary.",
                    "Name: " + safe(data.name()) + "\nRole: " + safe(data.role())
                            + "\nSkills: " + safe(data.skills())
                            + "\nProjects: " + safe(data.projects())
                            + "\nEducation: " + safe(data.education())
                            + "\nExperience: " + safe(data.experience()));
            if (reply != null && !reply.isBlank()) {
                return new SummaryResult(reply.strip(), "ai");
            }
        } catch (Exception e) {
            // fall through to template
        }
        return new SummaryResult(templateSummary(data), "template (AI offline)");
    }

    public String templateSummary(ResumeData data) {
        StringBuilder sb = new StringBuilder();
        sb.append(safe(data.name()).isBlank() ? "I am a student" : "I am " + data.name().strip());
        if (!safe(data.role()).isBlank()) {
            sb.append(", ").append(data.role().strip());
        }
        sb.append(".");
        if (!safe(data.skills()).isBlank()) {
            sb.append(" My skills are ").append(data.skills().strip()).append(".");
        }
        if (!safe(data.projects()).isBlank()) {
            sb.append(" I built ").append(firstLine(data.projects())).append(".");
        }
        sb.append(" I am learning and looking for good opportunities to grow.");
        return sb.toString();
    }

    public byte[] generatePdf(ResumeData data, String designName) throws IOException {
        if (data.name() == null || data.name().isBlank()) {
            throw new IllegalArgumentException("Name is required for the resume.");
        }
        Color accent = DESIGNS.getOrDefault(
                designName == null ? "blue" : designName.toLowerCase(), DESIGNS.get("blue"));

        Document document = new Document();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try {
            PdfWriter.getInstance(document, out);
            document.open();
            Font nameFont = FontFactory.getFont(FontFactory.HELVETICA_BOLD, 22, accent);
            Font roleFont = FontFactory.getFont(FontFactory.HELVETICA, 13, Color.DARK_GRAY);
            Font headingFont = FontFactory.getFont(FontFactory.HELVETICA_BOLD, 14, accent);
            Font bodyFont = FontFactory.getFont(FontFactory.HELVETICA, 11, Color.BLACK);

            document.add(new Paragraph(data.name().strip(), nameFont));
            if (!safe(data.role()).isBlank()) {
                document.add(new Paragraph(data.role().strip(), roleFont));
            }
            String contact = joinNonBlank(" | ", data.email(), data.phone(), data.city(), data.links());
            if (!contact.isBlank()) {
                document.add(new Paragraph(contact, bodyFont));
            }
            addSection(document, headingFont, bodyFont, "Summary", data.summary());
            addSection(document, headingFont, bodyFont, "Skills", data.skills());
            addSection(document, headingFont, bodyFont, "Projects", data.projects());
            addSection(document, headingFont, bodyFont, "Education", data.education());
            addSection(document, headingFont, bodyFont, "Experience", data.experience());
            document.close();
        } catch (Exception e) {
            throw new IOException("Could not create resume PDF: " + e.getMessage(), e);
        }
        byte[] bytes = out.toByteArray();
        workspace.writeBytes("generated-resume/" + WebsiteService.slugify(data.name()) + "-resume.pdf", bytes);
        return bytes;
    }

    private void addSection(Document document, Font heading, Font body,
                            String title, String content) throws Exception {
        if (content == null || content.isBlank()) {
            return;
        }
        Paragraph headingParagraph = new Paragraph(title, heading);
        headingParagraph.setSpacingBefore(14);
        document.add(headingParagraph);
        for (String line : content.split("\\R")) {
            if (!line.isBlank()) {
                document.add(new Paragraph(line.strip(), body));
            }
        }
    }

    private static String safe(String value) {
        return value == null ? "" : value.strip();
    }

    private static String firstLine(String text) {
        return text.strip().split("\\R")[0];
    }

    private static String joinNonBlank(String separator, String... values) {
        StringBuilder sb = new StringBuilder();
        for (String value : values) {
            if (value != null && !value.isBlank()) {
                if (!sb.isEmpty()) {
                    sb.append(separator);
                }
                sb.append(value.strip());
            }
        }
        return sb.toString();
    }
}
