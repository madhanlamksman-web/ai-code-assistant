package com.madhan.aicodeassistant.service;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.stream.Stream;

/**
 * All file writing goes through here. Rule: files live ONLY inside the
 * workspace folder. Absolute paths, ".." escapes and secret files
 * (.env, keys) are blocked.
 */
@Service
public class WorkspaceService {

    private static final Set<String> BLOCKED_NAMES = Set.of(
            ".env", "id_rsa", "id_ed25519", "credentials.json");
    private static final Set<String> BLOCKED_SUFFIXES = Set.of(
            ".pem", ".key", ".p12", ".pfx");

    private final Path root;

    public WorkspaceService(@Value("${app.workspace-dir:workspace}") String workspaceDir) {
        this.root = Path.of(workspaceDir).toAbsolutePath().normalize();
    }

    public Path root() {
        return root;
    }

    /** Resolve a user/model supplied relative path safely inside workspace. */
    public Path resolveSafe(String relativePath) {
        if (relativePath == null || relativePath.isBlank()) {
            throw new IllegalArgumentException("File path is empty.");
        }
        String cleaned = relativePath.replace('\\', '/').trim();
        Path relative = Path.of(cleaned);
        if (relative.isAbsolute() || cleaned.startsWith("/") || cleaned.matches("^[A-Za-z]:.*")) {
            throw new IllegalArgumentException("Absolute paths are not allowed: " + relativePath);
        }
        String fileName = relative.getFileName() == null ? "" : relative.getFileName().toString().toLowerCase();
        if (BLOCKED_NAMES.contains(fileName)
                || BLOCKED_SUFFIXES.stream().anyMatch(fileName::endsWith)) {
            throw new IllegalArgumentException("Secret files are not allowed: " + relativePath);
        }
        Path target = root.resolve(relative).normalize();
        if (!target.startsWith(root)) {
            throw new IllegalArgumentException("File escapes the workspace: " + relativePath);
        }
        return target;
    }

    public Path writeText(String relativePath, String content) throws IOException {
        Path target = resolveSafe(relativePath);
        Files.createDirectories(target.getParent());
        Files.writeString(target, content == null ? "" : content, StandardCharsets.UTF_8);
        return target;
    }

    public Path writeBytes(String relativePath, byte[] bytes) throws IOException {
        Path target = resolveSafe(relativePath);
        Files.createDirectories(target.getParent());
        Files.write(target, bytes);
        return target;
    }

    public String readText(String relativePath) throws IOException {
        Path target = resolveSafe(relativePath);
        if (!Files.isRegularFile(target)) {
            throw new IllegalArgumentException("File not found in workspace: " + relativePath);
        }
        return Files.readString(target, StandardCharsets.UTF_8);
    }

    /** Relative paths of all files inside workspace (max 500). */
    public List<String> listFiles() throws IOException {
        if (!Files.isDirectory(root)) {
            return List.of();
        }
        List<String> files = new ArrayList<>();
        try (Stream<Path> walk = Files.walk(root)) {
            walk.filter(Files::isRegularFile)
                    .limit(500)
                    .forEach(p -> files.add(root.relativize(p).toString().replace('\\', '/')));
        }
        files.sort(String::compareTo);
        return files;
    }

    public String relative(Path path) {
        return root.relativize(path.toAbsolutePath().normalize()).toString().replace('\\', '/');
    }
}
