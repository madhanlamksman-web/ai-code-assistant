package com.madhan.aicodeassistant.service;

import org.springframework.stereotype.Service;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.TimeUnit;

/**
 * Tools tab fixed commands only: run tests, Git status, Git save.
 * No user input is ever turned into a shell command.
 */
@Service
public class ToolsService {

    private final SecretScanner secretScanner;

    public ToolsService(SecretScanner secretScanner) {
        this.secretScanner = secretScanner;
    }

    public record CommandResult(boolean success, String output) {
    }

    public CommandResult runTests() {
        // Fixed command. Try mvn, then Windows mvn.cmd.
        CommandResult result = run(List.of("mvn", "-q", "test"), 600);
        if (!result.success() && result.output().contains("Cannot run program")) {
            result = run(List.of("mvn.cmd", "-q", "test"), 600);
        }
        return result;
    }

    public CommandResult gitStatus() {
        return run(List.of("git", "status", "--short"), 60);
    }

    public CommandResult gitSave(String message) throws IOException {
        String safeMessage = message == null || message.isBlank()
                ? "Save work from AI Code Assistant" : message.strip();
        if (safeMessage.length() > 120) {
            safeMessage = safeMessage.substring(0, 120);
        }
        // Secret check before commit: block if workspace has likely secrets.
        List<SecretScanner.Finding> findings = secretScanner.scanWorkspace();
        if (!findings.isEmpty()) {
            StringBuilder sb = new StringBuilder("Git save blocked. Possible secrets found:\n");
            findings.forEach(f -> sb.append(f.file()).append(" line ").append(f.line())
                    .append(" (").append(f.type()).append(")\n"));
            sb.append("Remove them first, then save again.");
            return new CommandResult(false, sb.toString());
        }
        CommandResult add = run(List.of("git", "add", "-A"), 60);
        if (!add.success()) {
            return add;
        }
        return run(List.of("git", "commit", "-m", safeMessage), 60);
    }

    private CommandResult run(List<String> command, int timeoutSeconds) {
        try {
            Process process = new ProcessBuilder(command)
                    .directory(new File(System.getProperty("user.dir")))
                    .redirectErrorStream(true)
                    .start();
            String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
            boolean finished = process.waitFor(timeoutSeconds, TimeUnit.SECONDS);
            if (!finished) {
                process.destroyForcibly();
                return new CommandResult(false, output + "\nCommand timed out.");
            }
            if (output.length() > 20_000) {
                output = output.substring(output.length() - 20_000);
            }
            return new CommandResult(process.exitValue() == 0,
                    output.isBlank() ? "(no output)" : output);
        } catch (Exception e) {
            return new CommandResult(false, "Cannot run program " + command.get(0) + ": " + e.getMessage());
        }
    }
}
