package com.madhan.aicodeassistant.web;

import com.madhan.aicodeassistant.ollama.OllamaClient;
import com.madhan.aicodeassistant.ollama.OllamaUnavailableException;
import com.madhan.aicodeassistant.service.AgentService;
import com.madhan.aicodeassistant.service.ChatService;
import com.madhan.aicodeassistant.service.EditService;
import com.madhan.aicodeassistant.service.PptService;
import com.madhan.aicodeassistant.service.ResumeService;
import com.madhan.aicodeassistant.service.SecretScanner;
import com.madhan.aicodeassistant.service.ToolsService;
import com.madhan.aicodeassistant.service.WebsiteService;
import com.madhan.aicodeassistant.service.WorkspaceService;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

/** All API endpoints for the 7 tabs. Input sizes are limited. */
@RestController
@RequestMapping("/api")
public class ApiController {

    private static final int MAX_MESSAGE = 20_000;
    private static final int MAX_FIELD = 5_000;

    private final OllamaClient ollama;
    private final ChatService chatService;
    private final AgentService agentService;
    private final EditService editService;
    private final WebsiteService websiteService;
    private final PptService pptService;
    private final ResumeService resumeService;
    private final ToolsService toolsService;
    private final SecretScanner secretScanner;
    private final WorkspaceService workspace;

    public ApiController(OllamaClient ollama, ChatService chatService, AgentService agentService,
                         EditService editService, WebsiteService websiteService, PptService pptService,
                         ResumeService resumeService, ToolsService toolsService,
                         SecretScanner secretScanner, WorkspaceService workspace) {
        this.ollama = ollama;
        this.chatService = chatService;
        this.agentService = agentService;
        this.editService = editService;
        this.websiteService = websiteService;
        this.pptService = pptService;
        this.resumeService = resumeService;
        this.toolsService = toolsService;
        this.secretScanner = secretScanner;
        this.workspace = workspace;
    }

    // ---------- request records ----------
    public record ChatRequest(String message, String model) {
    }

    public record AgentRequest(String task, String model) {
    }

    public record EditProposeRequest(String path, String instruction, String model) {
    }

    public record IdRequest(String id) {
    }

    public record PathRequest(String path) {
    }

    public record WebsiteForm(String businessName, String businessType, String phone,
                              String address, String services, String timings) {
    }

    public record OutlineRequest(String topic, Integer slideCount, String model) {
    }

    public record PptRequest(String title, String subtitle, String author, String theme,
                             List<PptService.Slide> slides) {
    }

    public record ResumeForm(String name, String role, String email, String phone, String city,
                             String summary, String skills, String projects, String education,
                             String experience, String links, String design, String model) {
        ResumeService.ResumeData toData() {
            return new ResumeService.ResumeData(name, role, email, phone, city, summary,
                    skills, projects, education, experience, links);
        }
    }

    public record ExplainRequest(String error, String model) {
    }

    public record GitSaveRequest(String message) {
    }

    // ---------- health ----------
    @GetMapping("/health")
    public Map<String, Object> health() {
        return Map.of("status", "UP", "ollamaUp", ollama.isUp(),
                "app", "AI Code Assistant (Java)");
    }

    // ---------- Chat ----------
    @PostMapping("/chat")
    public ChatService.ChatResult chat(@RequestBody ChatRequest request) {
        requireText(request.message(), "Message", MAX_MESSAGE);
        return chatService.chat(request.message(), request.model());
    }

    // ---------- Agent ----------
    @PostMapping("/agent")
    public AgentService.AgentResult agent(@RequestBody AgentRequest request) throws IOException {
        requireText(request.task(), "Task", MAX_MESSAGE);
        return agentService.run(request.task(), request.model());
    }

    @GetMapping("/files")
    public Map<String, Object> files() throws IOException {
        return Map.of("files", workspace.listFiles());
    }

    /** Preview a workspace HTML file safely (sandboxed, no scripts from other origins). */
    @GetMapping(value = "/preview", produces = MediaType.TEXT_HTML_VALUE)
    public ResponseEntity<String> preview(@RequestParam String path) throws IOException {
        if (!path.toLowerCase().endsWith(".html")) {
            throw new IllegalArgumentException("Only .html files can be previewed.");
        }
        String html = workspace.readText(path);
        return ResponseEntity.ok()
                .header("Content-Security-Policy", "sandbox allow-scripts")
                .header("X-Content-Type-Options", "nosniff")
                .body(html);
    }

    // ---------- Edit File ----------
    @PostMapping("/edit/propose")
    public EditService.ProposalView propose(@RequestBody EditProposeRequest request) throws IOException {
        requireText(request.path(), "File path", 500);
        requireText(request.instruction(), "Instruction", MAX_MESSAGE);
        return editService.propose(request.path(), request.instruction(), request.model());
    }

    @PostMapping("/edit/approve")
    public Map<String, Object> approve(@RequestBody IdRequest request) throws IOException {
        return Map.of("saved", editService.approve(request.id()));
    }

    @PostMapping("/edit/reject")
    public Map<String, Object> reject(@RequestBody IdRequest request) {
        editService.reject(request.id());
        return Map.of("rejected", true);
    }

    @PostMapping("/edit/undo")
    public Map<String, Object> undo(@RequestBody PathRequest request) throws IOException {
        return Map.of("restored", editService.undo(request.path()));
    }

    // ---------- Website ----------
    @PostMapping("/website")
    public Map<String, Object> website(@RequestBody WebsiteForm form) throws IOException {
        WebsiteService.WebsiteResult result = websiteService.generate(
                new WebsiteService.WebsiteRequest(form.businessName(), form.businessType(),
                        form.phone(), form.address(), form.services(), form.timings()));
        return Map.of("file", result.file(),
                "previewUrl", "/api/preview?path=" + result.file());
    }

    // ---------- PPT ----------
    @PostMapping("/ppt/outline")
    public PptService.OutlineResult outline(@RequestBody OutlineRequest request) {
        requireText(request.topic(), "Topic", MAX_FIELD);
        int count = request.slideCount() == null ? 5 : request.slideCount();
        return pptService.outline(request.topic(), count, request.model());
    }

    @PostMapping("/ppt")
    public ResponseEntity<byte[]> ppt(@RequestBody PptRequest request) throws IOException {
        requireText(request.title(), "Title", MAX_FIELD);
        byte[] bytes = pptService.generatePptx(request.title(), request.subtitle(),
                request.author(), request.theme(), request.slides());
        return download(bytes,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "presentation.pptx");
    }

    // ---------- Resume ----------
    @PostMapping("/resume/summary")
    public ResumeService.SummaryResult summary(@RequestBody ResumeForm form) {
        return resumeService.helpSummary(form.toData(), form.model());
    }

    @PostMapping("/resume")
    public ResponseEntity<byte[]> resume(@RequestBody ResumeForm form) throws IOException {
        byte[] bytes = resumeService.generatePdf(form.toData(), form.design());
        return download(bytes, MediaType.APPLICATION_PDF_VALUE, "resume.pdf");
    }

    // ---------- Tools ----------
    @PostMapping("/tools/run-tests")
    public ToolsService.CommandResult runTests() {
        return toolsService.runTests();
    }

    @PostMapping("/tools/git-status")
    public ToolsService.CommandResult gitStatus() {
        return toolsService.gitStatus();
    }

    @PostMapping("/tools/git-save")
    public ToolsService.CommandResult gitSave(@RequestBody(required = false) GitSaveRequest request)
            throws IOException {
        return toolsService.gitSave(request == null ? null : request.message());
    }

    @PostMapping("/tools/explain-error")
    public Map<String, Object> explainError(@RequestBody ExplainRequest request) {
        requireText(request.error(), "Error text", MAX_MESSAGE);
        return Map.of("answer", chatService.explainError(request.error(), request.model()));
    }

    @PostMapping("/tools/secret-check")
    public Map<String, Object> secretCheck() throws IOException {
        List<SecretScanner.Finding> findings = secretScanner.scanWorkspace();
        return Map.of("clean", findings.isEmpty(), "findings", findings);
    }

    // ---------- helpers ----------
    private ResponseEntity<byte[]> download(byte[] bytes, String contentType, String filename) {
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + filename + "\"")
                .contentType(MediaType.parseMediaType(contentType))
                .body(bytes);
    }

    private void requireText(String value, String label, int maxLength) {
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException(label + " is required.");
        }
        if (value.length() > maxLength) {
            throw new IllegalArgumentException(label + " is too long (max " + maxLength + " characters).");
        }
    }

    @ExceptionHandler(OllamaUnavailableException.class)
    public ResponseEntity<Map<String, Object>> ollamaDown(OllamaUnavailableException e) {
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .body(Map.of("error", e.getMessage()));
    }

    @ExceptionHandler({IllegalArgumentException.class, IllegalStateException.class})
    public ResponseEntity<Map<String, Object>> badInput(RuntimeException e) {
        return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
    }

    @ExceptionHandler(IOException.class)
    public ResponseEntity<Map<String, Object>> ioError(IOException e) {
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .body(Map.of("error", "File error: " + e.getMessage()));
    }
}
