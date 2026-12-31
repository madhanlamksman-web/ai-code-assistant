package com.madhan.aicodeassistant.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.madhan.aicodeassistant.ollama.OllamaClient;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/**
 * Agent mode: AI returns files as JSON, we write them ONLY inside a new
 * workspace/agent-... folder. Unsafe paths are skipped and reported.
 */
@Service
public class AgentService {

    static final int MAX_FILES = 20;
    static final int MAX_FILE_CHARS = 200_000;

    private final OllamaClient ollama;
    private final ChatService chatService;
    private final WorkspaceService workspace;
    private final ObjectMapper mapper = new ObjectMapper();

    public AgentService(OllamaClient ollama, ChatService chatService, WorkspaceService workspace) {
        this.ollama = ollama;
        this.chatService = chatService;
        this.workspace = workspace;
    }

    public record AgentFile(String path, String content) {
    }

    public record AgentResult(String folder, List<String> createdFiles, List<String> skipped) {
    }

    public AgentResult run(String task, String requestedModel) throws IOException {
        String model = chatService.resolveModel(requestedModel);
        String reply = ollama.chat(model, Prompts.AGENT_STYLE,
                "Create files for this task. Return ONLY JSON "
                        + "{\"files\":[{\"path\":\"...\",\"content\":\"...\"}]}.\n\nTask: " + task);
        List<AgentFile> files = parseFiles(reply);
        if (files.isEmpty()) {
            // One retry with a stricter instruction, like the Python version.
            reply = ollama.chat(model, Prompts.AGENT_STYLE,
                    "Your last reply was not valid JSON. Output ONLY valid JSON, no explanation. "
                            + "Default language is Java only (.java files) unless the task explicitly names another language. "
                            + "Task: " + task);
            files = parseFiles(reply);
        }
        if (files.isEmpty()) {
            throw new IllegalStateException(
                    "The model did not return usable files. Try the Smart model or a simpler task.");
        }
        String folder = "agent-" + LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss"))
                + "-" + UUID.randomUUID().toString().substring(0, 6);
        List<String> created = new ArrayList<>();
        List<String> skipped = new ArrayList<>();
        for (AgentFile file : files) {
            try {
                // The model's path itself must stay inside the agent folder:
                // "../evil.txt" would otherwise land in the workspace root.
                Path relative = Path.of(file.path().replace('\\', '/')).normalize();
                if (relative.isAbsolute() || relative.startsWith("..")) {
                    skipped.add(file.path() + " (path escapes the agent folder)");
                    continue;
                }
                if (file.content().length() > MAX_FILE_CHARS) {
                    skipped.add(file.path() + " (too big)");
                    continue;
                }
                Path written = workspace.writeText(folder + "/" + file.path(), file.content());
                created.add(workspace.relative(written));
            } catch (IllegalArgumentException e) {
                skipped.add(file.path() + " (" + e.getMessage() + ")");
            }
        }
        return new AgentResult(folder, created, skipped);
    }

    /** Extract {"files":[...]} from a model reply that may contain extra text. */
    public List<AgentFile> parseFiles(String reply) {
        List<AgentFile> files = new ArrayList<>();
        if (reply == null) {
            return files;
        }
        int start = reply.indexOf('{');
        int end = reply.lastIndexOf('}');
        if (start < 0 || end <= start) {
            return files;
        }
        try {
            JsonNode root = mapper.readTree(reply.substring(start, end + 1));
            JsonNode array = root.path("files");
            if (!array.isArray()) {
                return files;
            }
            for (JsonNode node : array) {
                if (files.size() >= MAX_FILES) {
                    break;
                }
                String path = node.path("path").asText("");
                String content = node.path("content").asText("");
                if (!path.isBlank()) {
                    files.add(new AgentFile(path, content));
                }
            }
        } catch (Exception e) {
            return List.of();
        }
        return files;
    }
}
