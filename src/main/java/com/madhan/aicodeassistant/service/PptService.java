package com.madhan.aicodeassistant.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.madhan.aicodeassistant.ollama.OllamaClient;
import org.apache.poi.sl.usermodel.TextParagraph;
import org.apache.poi.xslf.usermodel.XMLSlideShow;
import org.apache.poi.xslf.usermodel.XSLFSlide;
import org.apache.poi.xslf.usermodel.XSLFTextBox;
import org.apache.poi.xslf.usermodel.XSLFTextParagraph;
import org.apache.poi.xslf.usermodel.XSLFTextRun;
import org.springframework.stereotype.Service;

import java.awt.Color;
import java.awt.Dimension;
import java.awt.Rectangle;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * PPT tab: AI outline (template fallback if AI is offline) and a real
 * 16:9 .pptx file made with Apache POI.
 */
@Service
public class PptService {

    private final OllamaClient ollama;
    private final ChatService chatService;
    private final WorkspaceService workspace;
    private final ObjectMapper mapper = new ObjectMapper();

    public PptService(OllamaClient ollama, ChatService chatService, WorkspaceService workspace) {
        this.ollama = ollama;
        this.chatService = chatService;
        this.workspace = workspace;
    }

    public record Slide(String title, List<String> points) {
    }

    public record OutlineResult(List<Slide> slides, String source) {
    }

    private record Theme(Color primary, Color background, Color text) {
    }

    private static final Map<String, Theme> THEMES = Map.of(
            "blue", new Theme(new Color(0x17, 0x3A, 0x7A), Color.WHITE, new Color(0x1C, 0x24, 0x30)),
            "green", new Theme(new Color(0x14, 0x6B, 0x3A), new Color(0xF2, 0xFB, 0xF5), new Color(0x1C, 0x24, 0x30)),
            "dark", new Theme(new Color(0xF5, 0xB0, 0x20), new Color(0x14, 0x18, 0x22), Color.WHITE),
            "purple", new Theme(new Color(0x5B, 0x2E, 0xA6), new Color(0xF7, 0xF3, 0xFF), new Color(0x1C, 0x24, 0x30)));

    public OutlineResult outline(String topic, int slideCount, String requestedModel) {
        int count = Math.max(3, Math.min(15, slideCount));
        try {
            String model = chatService.resolveModel(requestedModel);
            String reply = ollama.chat(model,
                    "You make presentation outlines. Return ONLY JSON, no explanation.",
                    "Topic: " + topic + "\nMake " + count + " slides. Return ONLY JSON: "
                            + "{\"slides\":[{\"title\":\"...\",\"points\":[\"point 1\",\"point 2\",\"point 3\"]}]}");
            List<Slide> slides = parseSlides(reply);
            if (!slides.isEmpty()) {
                return new OutlineResult(slides, "ai");
            }
        } catch (Exception e) {
            // fall through to template
        }
        return new OutlineResult(templateOutline(topic, count), "template (AI offline or unclear reply)");
    }

    public List<Slide> parseSlides(String reply) {
        List<Slide> slides = new ArrayList<>();
        if (reply == null) {
            return slides;
        }
        int start = reply.indexOf('{');
        int end = reply.lastIndexOf('}');
        if (start < 0 || end <= start) {
            return slides;
        }
        try {
            JsonNode array = mapper.readTree(reply.substring(start, end + 1)).path("slides");
            if (!array.isArray()) {
                return slides;
            }
            for (JsonNode node : array) {
                String title = node.path("title").asText("Slide");
                List<String> points = new ArrayList<>();
                JsonNode pts = node.path("points");
                if (pts.isArray()) {
                    pts.forEach(p -> points.add(p.asText("")));
                }
                slides.add(new Slide(title, points));
            }
        } catch (Exception e) {
            return List.of();
        }
        return slides;
    }

    public List<Slide> templateOutline(String topic, int count) {
        String t = topic == null || topic.isBlank() ? "My Topic" : topic.strip();
        List<Slide> slides = new ArrayList<>();
        slides.add(new Slide("Introduction to " + t,
                List.of("What is " + t, "Why it is important", "What we will learn")));
        for (int i = 2; i < count; i++) {
            slides.add(new Slide(t + " - Part " + i,
                    List.of("Main point about " + t, "Example", "Key takeaway")));
        }
        slides.add(new Slide("Conclusion",
                List.of("Summary of " + t, "Future scope", "Questions")));
        return slides;
    }

    /** Build the .pptx bytes and also save a copy in workspace/generated-ppt/. */
    public byte[] generatePptx(String title, String subtitle, String author,
                               String themeName, List<Slide> slides) throws IOException {
        Theme theme = THEMES.getOrDefault(
                themeName == null ? "blue" : themeName.toLowerCase(), THEMES.get("blue"));
        List<Slide> safeSlides = (slides == null || slides.isEmpty())
                ? templateOutline(title, 5) : slides;

        try (XMLSlideShow ppt = new XMLSlideShow()) {
            ppt.setPageSize(new Dimension(960, 540)); // 16:9
            // Title slide
            XSLFSlide titleSlide = ppt.createSlide();
            paintBackground(titleSlide, theme.primary());
            addText(titleSlide, title == null || title.isBlank() ? "Presentation" : title,
                    60, 170, 840, 90, 44, true, Color.WHITE);
            if (subtitle != null && !subtitle.isBlank()) {
                addText(titleSlide, subtitle, 60, 270, 840, 50, 24, false, Color.WHITE);
            }
            if (author != null && !author.isBlank()) {
                addText(titleSlide, author, 60, 440, 840, 40, 18, false, Color.WHITE);
            }
            // Content slides
            for (Slide slide : safeSlides) {
                XSLFSlide s = ppt.createSlide();
                paintBackground(s, theme.background());
                addText(s, slide.title(), 50, 30, 860, 60, 32, true, theme.primary());
                XSLFTextBox box = s.createTextBox();
                box.setAnchor(new Rectangle(60, 120, 840, 380));
                boolean first = true;
                for (String point : slide.points()) {
                    XSLFTextParagraph paragraph = first ? box.getTextParagraphs().get(0)
                            : box.addNewTextParagraph();
                    first = false;
                    paragraph.setBullet(true);
                    XSLFTextRun run = paragraph.addNewTextRun();
                    run.setText(point == null ? "" : point);
                    run.setFontSize(22.0);
                    run.setFontColor(theme.text());
                }
            }
            // Thank-you slide
            XSLFSlide thanks = ppt.createSlide();
            paintBackground(thanks, theme.primary());
            addText(thanks, "Thank You", 60, 220, 840, 80, 44, true, Color.WHITE);

            ByteArrayOutputStream out = new ByteArrayOutputStream();
            ppt.write(out);
            byte[] bytes = out.toByteArray();
            workspace.writeBytes("generated-ppt/" + WebsiteService.slugify(title) + ".pptx", bytes);
            return bytes;
        }
    }

    private void paintBackground(XSLFSlide slide, Color color) {
        slide.getBackground().setFillColor(color);
    }

    private void addText(XSLFSlide slide, String text, int x, int y, int w, int h,
                         double fontSize, boolean bold, Color color) {
        XSLFTextBox box = slide.createTextBox();
        box.setAnchor(new Rectangle(x, y, w, h));
        XSLFTextParagraph paragraph = box.getTextParagraphs().get(0);
        paragraph.setTextAlign(TextParagraph.TextAlign.LEFT);
        XSLFTextRun run = paragraph.addNewTextRun();
        run.setText(text);
        run.setFontSize(fontSize);
        run.setBold(bold);
        run.setFontColor(color);
    }
}
