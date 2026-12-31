package com.madhan.aicodeassistant.service;

import com.madhan.aicodeassistant.ollama.OllamaClient;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Edit File tab: AI proposes new content for a workspace file, user sees a
 * simple line diff, then Approve writes, Reject discards, Undo restores.
 */
@Service
public class EditService {

    private final OllamaClient ollama;
    private final ChatService chatService;
    private final WorkspaceService workspace;

    private record Proposal(String path, String oldContent, String newContent) {
    }

    private final Map<String, Proposal> proposals = new ConcurrentHashMap<>();
    private final Map<String, String> undoBackup = new ConcurrentHashMap<>();

    public EditService(OllamaClient ollama, ChatService chatService, WorkspaceService workspace) {
        this.ollama = ollama;
        this.chatService = chatService;
        this.workspace = workspace;
    }

    public record ProposalView(String id, String path, String diff, String newContent) {
    }

    public ProposalView propose(String path, String instruction, String requestedModel) throws IOException {
        String oldContent = workspace.readText(path);
        if (oldContent.length() > 100_000) {
            throw new IllegalArgumentException("File is too big to edit here (max 100000 characters).");
        }
        String model = chatService.resolveModel(requestedModel);
        String reply = ollama.chat(model, Prompts.EDIT_STYLE,
                "Instruction: " + instruction + "\n\nCurrent file content:\n" + oldContent
                        + "\n\nReturn ONLY the complete new file content.");
        String newContent = stripCodeFence(reply);
        String id = UUID.randomUUID().toString();
        proposals.put(id, new Proposal(path, oldContent, newContent));
        return new ProposalView(id, path, lineDiff(oldContent, newContent), newContent);
    }

    public String approve(String id) throws IOException {
        Proposal proposal = proposals.remove(id);
        if (proposal == null) {
            throw new IllegalArgumentException("This edit proposal was not found. Propose again.");
        }
        undoBackup.put(proposal.path(), proposal.oldContent());
        workspace.writeText(proposal.path(), proposal.newContent());
        return proposal.path();
    }

    public void reject(String id) {
        proposals.remove(id);
    }

    public String undo(String path) throws IOException {
        String previous = undoBackup.remove(path);
        if (previous == null) {
            throw new IllegalArgumentException("Nothing to undo for " + path);
        }
        workspace.writeText(path, previous);
        return path;
    }

    static String stripCodeFence(String text) {
        if (text == null) {
            return "";
        }
        String trimmed = text.strip();
        if (trimmed.startsWith("```")) {
            int firstNewline = trimmed.indexOf('\n');
            int lastFence = trimmed.lastIndexOf("```");
            if (firstNewline > 0 && lastFence > firstNewline) {
                return trimmed.substring(firstNewline + 1, lastFence).strip() + "\n";
            }
        }
        return text;
    }

    /** Simple line diff using longest common subsequence. */
    public static String lineDiff(String oldText, String newText) {
        String[] a = oldText.split("\\R", -1);
        String[] b = newText.split("\\R", -1);
        int n = a.length;
        int m = b.length;
        int[][] lcs = new int[n + 1][m + 1];
        for (int i = n - 1; i >= 0; i--) {
            for (int j = m - 1; j >= 0; j--) {
                lcs[i][j] = a[i].equals(b[j]) ? lcs[i + 1][j + 1] + 1
                        : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
            }
        }
        List<String> lines = new ArrayList<>();
        int i = 0;
        int j = 0;
        while (i < n && j < m) {
            if (a[i].equals(b[j])) {
                lines.add("  " + a[i]);
                i++;
                j++;
            } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
                lines.add("- " + a[i]);
                i++;
            } else {
                lines.add("+ " + b[j]);
                j++;
            }
        }
        while (i < n) {
            lines.add("- " + a[i++]);
        }
        while (j < m) {
            lines.add("+ " + b[j++]);
        }
        return String.join("\n", lines);
    }
}
