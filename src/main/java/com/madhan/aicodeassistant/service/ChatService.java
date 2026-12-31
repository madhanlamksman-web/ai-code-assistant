package com.madhan.aicodeassistant.service;

import com.madhan.aicodeassistant.ollama.OllamaClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** Chat: Java code by default, never-refuse, one automatic retry. */
@Service
public class ChatService {

    private final OllamaClient ollama;
    private final String fastModel;
    private final String smartModel;

    public ChatService(OllamaClient ollama,
                       @Value("${app.ollama.fast-model:qwen2.5-coder:1.5b}") String fastModel,
                       @Value("${app.ollama.smart-model:qwen2.5-coder:7b}") String smartModel) {
        this.ollama = ollama;
        this.fastModel = fastModel;
        this.smartModel = smartModel;
    }

    public record ChatResult(String answer, String model, boolean retried) {
    }

    /** Only the two known models are allowed; anything else means fast. */
    public String resolveModel(String requested) {
        if (requested != null && (requested.equalsIgnoreCase("smart")
                || requested.equals(smartModel))) {
            return smartModel;
        }
        return fastModel;
    }

    public ChatResult chat(String message, String requestedModel) {
        String model = resolveModel(requestedModel);
        String answer = ollama.chat(model, Prompts.CHAT_STYLE, message);
        boolean retried = false;
        if (CodeRequestDetector.needsCodeRetry(message, answer)) {
            String retryAnswer = ollama.chat(model, Prompts.CODE_RETRY_STYLE, message);
            // Show the retry answer; it is asked to be code-only.
            answer = retryAnswer;
            retried = true;
        }
        return new ChatResult(answer, model, retried);
    }

    public String explainError(String errorText, String requestedModel) {
        return ollama.chat(resolveModel(requestedModel), Prompts.EXPLAIN_ERROR_STYLE,
                "Explain this error and give the fix:\n\n" + errorText);
    }
}
