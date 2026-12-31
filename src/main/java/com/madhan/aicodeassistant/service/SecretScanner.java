package com.madhan.aicodeassistant.service;

import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/**
 * Scans workspace text files for likely secrets.
 * Reports file, line and type ONLY — never the secret value.
 */
@Service
public class SecretScanner {

    public record Finding(String file, int line, String type) {
    }

    private record Rule(String type, Pattern pattern) {
    }

    private static final List<Rule> RULES = List.of(
            new Rule("private key", Pattern.compile("-----BEGIN [A-Z ]*PRIVATE KEY-----")),
            new Rule("AWS access key", Pattern.compile("\\bAKIA[0-9A-Z]{16}\\b")),
            new Rule("API key assignment", Pattern.compile(
                    "(?i)\\b(api[_-]?key|secret|token|password|passwd)\\b\\s*[:=]\\s*[\"'][^\"'\\s]{8,}[\"']")),
            new Rule("Bearer token", Pattern.compile("(?i)\\bBearer\\s+[A-Za-z0-9._-]{20,}")),
            new Rule("GitHub token", Pattern.compile("\\bgh[pousr]_[A-Za-z0-9]{30,}\\b")));

    private static final long MAX_FILE_BYTES = 1_000_000;

    private final WorkspaceService workspace;

    public SecretScanner(WorkspaceService workspace) {
        this.workspace = workspace;
    }

    public List<Finding> scanWorkspace() throws IOException {
        Path root = workspace.root();
        if (!Files.isDirectory(root)) {
            return List.of();
        }
        List<Finding> findings = new ArrayList<>();
        try (Stream<Path> walk = Files.walk(root)) {
            for (Path file : walk.filter(Files::isRegularFile).limit(1000).toList()) {
                if (Files.size(file) > MAX_FILE_BYTES || isBinaryName(file)) {
                    continue;
                }
                String text;
                try {
                    text = Files.readString(file, StandardCharsets.UTF_8);
                } catch (Exception e) {
                    continue; // binary or unreadable: skip, do not crash
                }
                findings.addAll(scanText(workspace.relative(file), text));
            }
        }
        return findings;
    }

    /** Scan one text blob. Used by the workspace scan and by tests. */
    public List<Finding> scanText(String fileName, String text) {
        List<Finding> findings = new ArrayList<>();
        if (text == null) {
            return findings;
        }
        String[] lines = text.split("\\R", -1);
        for (int i = 0; i < lines.length; i++) {
            for (Rule rule : RULES) {
                if (rule.pattern().matcher(lines[i]).find()) {
                    findings.add(new Finding(fileName, i + 1, rule.type()));
                }
            }
        }
        return findings;
    }

    private boolean isBinaryName(Path file) {
        String name = file.getFileName().toString().toLowerCase();
        return name.endsWith(".pptx") || name.endsWith(".pdf") || name.endsWith(".png")
                || name.endsWith(".jpg") || name.endsWith(".jpeg") || name.endsWith(".zip")
                || name.endsWith(".class") || name.endsWith(".jar");
    }
}
