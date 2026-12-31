package com.madhan.aicodeassistant.service;

import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;

/**
 * Website tab: builds a mobile demo page for a local business.
 * Pure program code (no AI needed), user input is HTML-escaped.
 */
@Service
public class WebsiteService {

    private final WorkspaceService workspace;

    public WebsiteService(WorkspaceService workspace) {
        this.workspace = workspace;
    }

    public record WebsiteRequest(String businessName, String businessType, String phone,
                                 String address, String services, String timings) {
    }

    public record WebsiteResult(String file, String html) {
    }

    public WebsiteResult generate(WebsiteRequest request) throws IOException {
        String html = buildHtml(request);
        String slug = slugify(request.businessName());
        Path written = workspace.writeText("generated-websites/" + slug + ".html", html);
        return new WebsiteResult(workspace.relative(written), html);
    }

    public String buildHtml(WebsiteRequest r) {
        String name = requireText(r.businessName(), "Business name");
        String phoneDigits = validatePhone(r.phone());
        String type = blankTo(r.businessType(), "Business");
        String address = blankTo(r.address(), "");
        String timings = blankTo(r.timings(), "");
        List<String> services = r.services() == null ? List.of()
                : Arrays.stream(r.services().split(","))
                        .map(String::strip).filter(s -> !s.isEmpty()).limit(20).toList();

        StringBuilder serviceItems = new StringBuilder();
        for (String service : services) {
            serviceItems.append("<li>").append(escape(service)).append("</li>\n");
        }
        if (services.isEmpty()) {
            serviceItems.append("<li>Contact us for details</li>\n");
        }

        return """
                <!DOCTYPE html>
                <html lang="en">
                <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>%s</title>
                <style>
                  body{font-family:Arial,sans-serif;margin:0;background:#f6f7fb;color:#1c2430}
                  .banner{background:#ffb020;color:#1c2430;text-align:center;padding:8px;font-weight:bold}
                  header{background:#173a7a;color:#fff;padding:32px 20px;text-align:center}
                  main{max-width:640px;margin:0 auto;padding:20px}
                  .card{background:#fff;border-radius:14px;padding:18px;margin:14px 0;box-shadow:0 2px 10px rgba(0,0,0,.08)}
                  .btn{display:block;text-align:center;padding:14px;border-radius:12px;color:#fff;
                       text-decoration:none;font-weight:bold;margin:10px 0}
                  .call{background:#173a7a}.wa{background:#1faa55}
                  li{margin:8px 0}
                </style>
                </head>
                <body>
                <div class="banner">Demo concept — not the official website</div>
                <header><h1>%s</h1><p>%s</p></header>
                <main>
                  <div class="card"><h2>Our Services</h2><ul>
                %s</ul></div>
                  <div class="card"><h2>Visit Us</h2>
                    <p>%s</p><p>%s</p>
                    <a class="btn call" href="tel:+91%s">Call Now</a>
                    <a class="btn wa" href="https://wa.me/91%s?text=Hello%%2C%%20I%%20want%%20details">WhatsApp Us</a>
                  </div>
                </main>
                </body>
                </html>
                """.formatted(
                escape(name), escape(name), escape(type), serviceItems,
                escape(address), escape(timings), phoneDigits, phoneDigits);
    }

    /** Indian mobile: 10 digits, optional +91 / spaces / dashes. Returns 10 digits. */
    public static String validatePhone(String phone) {
        if (phone == null) {
            throw new IllegalArgumentException("Phone number is required.");
        }
        String digits = phone.replaceAll("[^0-9]", "");
        if (digits.length() == 12 && digits.startsWith("91")) {
            digits = digits.substring(2);
        }
        if (digits.length() != 10) {
            throw new IllegalArgumentException("Enter a correct 10-digit mobile number.");
        }
        return digits;
    }

    public static String escape(String text) {
        if (text == null) {
            return "";
        }
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&#39;");
    }

    static String slugify(String name) {
        String slug = name == null ? "business"
                : name.toLowerCase().replaceAll("[^a-z0-9]+", "-").replaceAll("^-+|-+$", "");
        return slug.isEmpty() ? "business" : slug;
    }

    private static String requireText(String value, String label) {
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException(label + " is required.");
        }
        return value.strip();
    }

    private static String blankTo(String value, String fallback) {
        return value == null || value.isBlank() ? fallback : value.strip();
    }
}
