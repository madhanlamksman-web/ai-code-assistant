package com.madhan.aicodeassistant;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.file.Path;

import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** Boots the real Spring Boot app and calls the API like the web page does. */
@SpringBootTest
@AutoConfigureMockMvc
class ApiSmokeTest {

    @TempDir
    static Path tempDir;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("app.workspace-dir", () -> tempDir.resolve("workspace").toString());
        // Point Ollama at a dead port so Chat gives the friendly error in tests.
        registry.add("app.ollama.base-url", () -> "http://localhost:59999");
    }

    @Autowired
    MockMvc mockMvc;

    @Test
    void healthAndHomePage() throws Exception {
        mockMvc.perform(get("/api/health"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("UP"))
                .andExpect(jsonPath("$.ollamaUp").value(false));
        mockMvc.perform(get("/index.html"))
                .andExpect(status().isOk())
                .andExpect(content().string(containsString("AI Code Assistant")));
    }

    @Test
    void chatGivesFriendlyErrorWhenOllamaOff() throws Exception {
        mockMvc.perform(post("/api/chat")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"message\":\"I want code for adding two numbers\",\"model\":\"fast\"}"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.error").value(containsString("Ollama is not running")));
    }

    @Test
    void websitePptResumeAndSecretCheck() throws Exception {
        mockMvc.perform(post("/api/website")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"businessName\":\"Smile Dental\",\"businessType\":\"clinic\","
                                + "\"phone\":\"9876543210\",\"address\":\"Kanchipuram\","
                                + "\"services\":\"Cleaning, Filling\",\"timings\":\"9 AM - 9 PM\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.file").value("generated-websites/smile-dental.html"));

        mockMvc.perform(post("/api/ppt/outline")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"topic\":\"Java\",\"slideCount\":5,\"model\":\"fast\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.slides.length()").value(5));

        byte[] pptx = mockMvc.perform(post("/api/ppt")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Java\",\"subtitle\":\"Basics\",\"author\":\"Madhan\","
                                + "\"theme\":\"blue\",\"slides\":[{\"title\":\"Intro\",\"points\":[\"One\",\"Two\"]}]}"))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsByteArray();
        org.junit.jupiter.api.Assertions.assertEquals('P', (char) pptx[0]);

        byte[] pdf = mockMvc.perform(post("/api/resume")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"Madhan P\",\"role\":\"Aspiring Java Developer\","
                                + "\"skills\":\"Java, HTML\",\"design\":\"blue\"}"))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsByteArray();
        org.junit.jupiter.api.Assertions.assertEquals("%PDF", new String(pdf, 0, 4));

        mockMvc.perform(post("/api/tools/secret-check"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.clean").value(true));
    }
}
