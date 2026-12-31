package com.madhan.aicodeassistant.ollama;

/** Friendly error shown to the user when local Ollama cannot be reached. */
public class OllamaUnavailableException extends RuntimeException {
    public OllamaUnavailableException(String message) {
        super(message);
    }
}
