package com.madhan.aicodeassistant.ollama;

/** Talks to the local Ollama server. Implemented with plain HTTP, no API key. */
public interface OllamaClient {

    /**
     * Send one system + user message and return the model's text answer.
     *
     * @throws OllamaUnavailableException if Ollama is not running or errors
     */
    String chat(String model, String systemPrompt, String userPrompt);

    /** True if the Ollama server answers. Never throws. */
    boolean isUp();
}
