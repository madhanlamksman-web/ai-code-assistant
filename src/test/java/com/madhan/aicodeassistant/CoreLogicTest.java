package com.madhan.aicodeassistant;

import com.madhan.aicodeassistant.ollama.OllamaClient;
import com.madhan.aicodeassistant.service.AgentService;
import com.madhan.aicodeassistant.service.ChatService;
import com.madhan.aicodeassistant.service.CodeRequestDetector;
import com.madhan.aicodeassistant.service.EditService;
import com.madhan.aicodeassistant.service.PptService;
import com.madhan.aicodeassistant.service.Prompts;
import com.madhan.aicodeassistant.service.ResumeService;
import com.madhan.aicodeassistant.service.SecretScanner;
import com.madhan.aicodeassistant.service.WebsiteService;
import com.madhan.aicodeassistant.service.WorkspaceService;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class CoreLogicTest {

    @TempDir
    Path tempDir;

    private WorkspaceService workspace() {
        return new WorkspaceService(tempDir.resolve("workspace").toString());
    }

    private OllamaClient fakeOllama(String... replies) {
        AtomicInteger index = new AtomicInteger();
        return new OllamaClient() {
            @Override
            public String chat(String model, String systemPrompt, String userPrompt) {
                int i = Math.min(index.getAndIncrement(), replies.length - 1);
                return replies[i];
            }

            @Override
            public boolean isUp() {
                return true;
            }
        };
    }

    // ---------- path safety ----------
    @Test
    void workspaceBlocksTraversal() {
        WorkspaceService ws = workspace();
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe("../evil.txt"));
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe("a/../../evil.txt"));
    }

    @Test
    void workspaceBlocksAbsoluteAndSecretFiles() {
        WorkspaceService ws = workspace();
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe("/etc/passwd"));
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe("C:\\Windows\\evil.txt"));
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe(".env"));
        assertThrows(IllegalArgumentException.class, () -> ws.resolveSafe("keys/private.pem"));
    }

    @Test
    void workspaceWritesAndListsInsideOnly() throws Exception {
        WorkspaceService ws = workspace();
        ws.writeText("demo/index.html", "<h1>Hi</h1>");
        assertEquals("<h1>Hi</h1>", ws.readText("demo/index.html"));
        assertEquals(List.of("demo/index.html"), ws.listFiles());
    }

    // ---------- chat retry / refusal ----------
    @Test
    void detectorFindsCodeRequests() {
        assertTrue(CodeRequestDetector.isCodeRequest("I want code for adding two numbers"));
        assertTrue(CodeRequestDetector.isCodeRequest("calculator code venum"));
        assertFalse(CodeRequestDetector.isCodeRequest("What is Java?"));
    }

    @Test
    void chatRetriesOnceAfterSorry() {
        ChatService chat = new ChatService(
                fakeOllama("Sorry, I cannot help with that.",
                        "```java\npublic class Main { public static void main(String[] a) { System.out.println(1+2); } }\n```"),
                "fast-model", "smart-model");
        ChatService.ChatResult result = chat.chat("I want code for adding two numbers", "fast");
        assertTrue(result.retried());
        assertTrue(result.answer().contains("public class Main"));
        assertEquals("fast-model", result.model());
    }

    @Test
    void chatDoesNotRetryGoodAnswer() {
        ChatService chat = new ChatService(
                fakeOllama("```java\nSystem.out.println(3);\n```"), "fast-model", "smart-model");
        ChatService.ChatResult result = chat.chat("Write Java code to print 3", "smart");
        assertFalse(result.retried());
        assertEquals("smart-model", result.model());
    }

    // ---------- Java-only default ----------
    @Test
    void promptsSayJavaOnlyByDefault() {
        for (String prompt : List.of(Prompts.CHAT_STYLE, Prompts.CODE_RETRY_STYLE,
                Prompts.AGENT_STYLE, Prompts.EDIT_STYLE, Prompts.EXPLAIN_ERROR_STYLE)) {
            assertTrue(prompt.contains("default and only language is Java"), prompt);
            assertTrue(prompt.contains("Never give Python code"), prompt);
            assertTrue(prompt.contains("explicitly"), prompt);
        }
        assertTrue(Prompts.CHAT_STYLE.contains("Never refuse"));
        assertTrue(Prompts.CODE_RETRY_STYLE.contains("Do NOT output Python"));
    }

    @Test
    void chatRetriesWhenModelAnswersPython() {
        // Madhan's real case: asked for code, model gave Python.
        ChatService chat = new ChatService(
                fakeOllama("```python\nprint(10 - 3)\n```",
                        "```java\npublic class Main { public static void main(String[] a) { System.out.println(10 - 3); } }\n```"),
                "fast-model", "smart-model");
        ChatService.ChatResult result = chat.chat("I want code to subtract two numbers", "fast");
        assertTrue(result.retried());
        assertTrue(result.answer().contains("public class Main"));
        assertFalse(result.answer().contains("```python"));
    }

    @Test
    void explicitPythonRequestIsObeyed() {
        assertTrue(CodeRequestDetector.userExplicitlyAskedNonJava("Give Python code to add numbers"));
        assertFalse(CodeRequestDetector.answerIsWrongLanguage(
                "Give Python code to add numbers", "```python\nprint(1+2)\n```"));
        assertFalse(CodeRequestDetector.needsCodeRetry(
                "Give Python code to add numbers", "```python\nprint(1+2)\n```"));
        // No language named -> Python answer is wrong language, Java is fine.
        assertTrue(CodeRequestDetector.answerIsWrongLanguage(
                "code for adding two numbers", "```python\nprint(1+2)\n```"));
        assertFalse(CodeRequestDetector.answerIsWrongLanguage(
                "code for adding two numbers",
                "```java\npublic class Main {}\n```\nRun: ```sh\njava Main\n```"));
    }

    @Test
    void unknownModelFallsBackToFast() {
        ChatService chat = new ChatService(fakeOllama("ok"), "fast-model", "smart-model");
        assertEquals("fast-model", chat.resolveModel("anything-else"));
    }

    // ---------- agent JSON ----------
    @Test
    void agentParsesJsonWithExtraText() {
        WorkspaceService ws = workspace();
        AgentService agent = new AgentService(fakeOllama("{}"),
                new ChatService(fakeOllama("x"), "f", "s"), ws);
        List<AgentService.AgentFile> files = agent.parseFiles(
                "Here you go: {\"files\":[{\"path\":\"index.html\",\"content\":\"<h1>Hi</h1>\"}]} done");
        assertEquals(1, files.size());
        assertEquals("index.html", files.get(0).path());
    }

    @Test
    void agentWritesFilesAndSkipsUnsafe() throws Exception {
        WorkspaceService ws = workspace();
        String reply = "{\"files\":["
                + "{\"path\":\"index.html\",\"content\":\"<h1>Hi</h1>\"},"
                + "{\"path\":\"../evil.txt\",\"content\":\"bad\"},"
                + "{\"path\":\".env\",\"content\":\"SECRET=1\"}]}";
        AgentService agent = new AgentService(fakeOllama(reply),
                new ChatService(fakeOllama("x"), "f", "s"), ws);
        AgentService.AgentResult result = agent.run("make a page", "fast");
        assertEquals(1, result.createdFiles().size());
        assertEquals(2, result.skipped().size());
        assertFalse(Files.exists(tempDir.resolve("evil.txt")));
    }

    // ---------- edit diff / approve / undo ----------
    @Test
    void editProposeApproveUndo() throws Exception {
        WorkspaceService ws = workspace();
        ws.writeText("page.html", "<h1>Old</h1>\n");
        EditService edit = new EditService(fakeOllama("<h1>New</h1>\n"),
                new ChatService(fakeOllama("x"), "f", "s"), ws);
        EditService.ProposalView proposal = edit.propose("page.html", "change heading", "fast");
        assertTrue(proposal.diff().contains("- <h1>Old</h1>"));
        assertTrue(proposal.diff().contains("+ <h1>New</h1>"));
        edit.approve(proposal.id());
        assertEquals("<h1>New</h1>\n", ws.readText("page.html"));
        edit.undo("page.html");
        assertEquals("<h1>Old</h1>\n", ws.readText("page.html"));
    }

    // ---------- website ----------
    @Test
    void websiteEscapesInputAndValidatesPhone() throws Exception {
        WebsiteService website = new WebsiteService(workspace());
        WebsiteService.WebsiteResult result = website.generate(new WebsiteService.WebsiteRequest(
                "<script>alert(1)</script> Dental", "clinic", "+91 98765 43210",
                "Kanchipuram", "Cleaning, Filling", "9 AM - 9 PM"));
        assertFalse(result.html().contains("<script>alert(1)</script>"));
        assertTrue(result.html().contains("&lt;script&gt;"));
        assertTrue(result.html().contains("Demo concept"));
        assertTrue(result.html().contains("wa.me/919876543210"));
        assertThrows(IllegalArgumentException.class, () -> WebsiteService.validatePhone("12345"));
    }

    // ---------- secret scanner ----------
    @Test
    void secretScannerReportsTypeNotValue() {
        SecretScanner scanner = new SecretScanner(workspace());
        List<SecretScanner.Finding> findings = scanner.scanText("app.txt",
                "hello\napi_key = \"sk-1234567890abcdef\"\nnormal line");
        assertEquals(1, findings.size());
        assertEquals(2, findings.get(0).line());
        assertFalse(findings.get(0).toString().contains("sk-1234567890abcdef"));
    }

    // ---------- PPT ----------
    @Test
    void pptTemplateFallbackAndRealFile() throws Exception {
        WorkspaceService ws = workspace();
        OllamaClient down = new OllamaClient() {
            @Override
            public String chat(String model, String systemPrompt, String userPrompt) {
                throw new RuntimeException("offline");
            }

            @Override
            public boolean isUp() {
                return false;
            }
        };
        PptService ppt = new PptService(down, new ChatService(down, "f", "s"), ws);
        PptService.OutlineResult outline = ppt.outline("Java", 5, "fast");
        assertEquals(5, outline.slides().size());
        assertTrue(outline.source().startsWith("template"));

        byte[] bytes = ppt.generatePptx("Java", "Basics", "Madhan", "blue", outline.slides());
        assertTrue(bytes.length > 5_000);
        assertEquals('P', (char) bytes[0]); // ZIP/PPTX magic
        assertEquals('K', (char) bytes[1]);
        assertTrue(Files.exists(ws.root().resolve("generated-ppt/java.pptx")));
    }

    // ---------- resume ----------
    @Test
    void resumePdfAndHonestTemplateSummary() throws Exception {
        WorkspaceService ws = workspace();
        OllamaClient down = new OllamaClient() {
            @Override
            public String chat(String model, String systemPrompt, String userPrompt) {
                throw new RuntimeException("offline");
            }

            @Override
            public boolean isUp() {
                return false;
            }
        };
        ResumeService resume = new ResumeService(down, new ChatService(down, "f", "s"), ws);
        ResumeService.ResumeData data = new ResumeService.ResumeData(
                "Madhan P", "Aspiring Java Developer", "madhan@example.com", "", "Kanchipuram",
                "", "Java, HTML, CSS", "StudyFlow student portal", "B.E. CSE", "", "");
        ResumeService.SummaryResult summary = resume.helpSummary(data, "fast");
        assertTrue(summary.source().startsWith("template"));
        assertTrue(summary.summary().contains("Java, HTML, CSS"));
        assertFalse(summary.summary().toLowerCase().contains("spring boot expert"));

        ResumeService.ResumeData withSummary = new ResumeService.ResumeData(
                data.name(), data.role(), data.email(), data.phone(), data.city(),
                summary.summary(), data.skills(), data.projects(), data.education(),
                data.experience(), data.links());
        byte[] pdf = resume.generatePdf(withSummary, "blue");
        assertTrue(pdf.length > 1_000);
        assertEquals("%PDF", new String(pdf, 0, 4));
    }
}
