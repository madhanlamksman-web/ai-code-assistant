package com.madhan.aicodeassistant.service;

import java.util.List;
import java.util.regex.Pattern;

/**
 * Decides when the small local model dodged a code request with a
 * "sorry" / refusal / no code, or answered in the wrong language
 * (Java is the only default), so the app can retry once.
 * Ported from the Python v18 logic, plus the Java-only rule.
 */
public final class CodeRequestDetector {

    private CodeRequestDetector() {
    }

    private static final List<String> CODE_WORDS = List.of(
            "code", "program", "programme", "script", "function", "class",
            "app", "application", "website", "webpage", "web page", "page",
            "query", "algorithm", "api", "calculator", "game", "form",
            "login", "crud", "project", "snippet", "venum", "kudu", "ezhuthu");

    private static final List<String> LANGUAGE_WORDS = List.of(
            "java", "python", "javascript", "typescript", "html", "css", "sql",
            "mysql", "c++", "c#", "php", "kotlin", "swift", "golang", "rust",
            "react", "node", "spring", "django", "flask", "jdbc", "servlet",
            "jsp", "android");

    private static final List<String> WRITE_WORDS = List.of(
            "write", "create", "make", "build", "give", "generate", "develop",
            "want", "need", "show", "provide", "send", "do", "help me");

    private static final List<Pattern> REFUSAL_PATTERNS = List.of(
            Pattern.compile("\\bsorry\\b"),
            Pattern.compile("\\bi can(?:not|'t| not)\\b"),
            Pattern.compile("\\bi'?m unable\\b"),
            Pattern.compile("\\bi am unable\\b"),
            Pattern.compile("\\bunable to\\b"),
            Pattern.compile("\\bas an ai\\b"),
            Pattern.compile("\\bi'?m not able\\b"),
            Pattern.compile("\\bnot possible\\b"),
            Pattern.compile("\\bcan'?t help\\b"),
            Pattern.compile("\\bcannot help\\b"),
            Pattern.compile("\\bi won'?t\\b"),
            Pattern.compile("\\bapolog"));

    private static final List<String> CODE_MARKERS = List.of(
            "public class", "public static", "def ", "function ", "class ",
            "import ", "#include", "select ", "insert into", "create table",
            "<html", "<div", "console.log", "system.out", "print(",
            "void ", "int main", "return ", "=>", "document.");

    public static boolean isCodeRequest(String text) {
        if (text == null) {
            return false;
        }
        String lowered = " " + text.toLowerCase() + " ";
        boolean hasCodeWord = CODE_WORDS.stream().anyMatch(lowered::contains);
        boolean hasLanguage = LANGUAGE_WORDS.stream().anyMatch(lowered::contains);
        boolean hasWrite = WRITE_WORDS.stream().anyMatch(lowered::contains);
        if (hasCodeWord && (hasWrite || hasLanguage)) {
            return true;
        }
        if (hasLanguage && hasWrite) {
            return true;
        }
        return lowered.contains("code");
    }

    public static boolean answerHasCode(String answer) {
        if (answer == null) {
            return false;
        }
        if (answer.contains("```")) {
            return true;
        }
        String lowered = answer.toLowerCase();
        return CODE_MARKERS.stream().anyMatch(lowered::contains);
    }

    public static boolean looksLikeRefusal(String answer) {
        if (answer == null) {
            return false;
        }
        String lowered = answer.toLowerCase();
        return REFUSAL_PATTERNS.stream().anyMatch(p -> p.matcher(lowered).find());
    }

    /** Languages/frameworks that count as the user explicitly asking non-Java. */
    private static final List<Pattern> EXPLICIT_NON_JAVA = List.of(
            Pattern.compile("\\bpython\\b"), Pattern.compile("\\bjavascript\\b"),
            Pattern.compile("\\btypescript\\b"), Pattern.compile("\\bhtml\\b"),
            Pattern.compile("\\bcss\\b"), Pattern.compile("\\bsql\\b"),
            Pattern.compile("\\bmysql\\b"), Pattern.compile("c\\+\\+"),
            Pattern.compile("c#"), Pattern.compile("\\bphp\\b"),
            Pattern.compile("\\bkotlin\\b"), Pattern.compile("\\bswift\\b"),
            Pattern.compile("\\bgolang\\b"), Pattern.compile("\\brust\\b"),
            Pattern.compile("\\bruby\\b"), Pattern.compile("\\breact\\b"),
            Pattern.compile("\\bnode\\.?js\\b"), Pattern.compile("\\bdjango\\b"),
            Pattern.compile("\\bflask\\b"), Pattern.compile("\\bwebsite\\b"),
            Pattern.compile("\\bweb ?page\\b"));

    /** Fence labels that are not Java (checked on the first code block only,
     *  so a later "how to run" shell block in a Java answer is fine). */
    private static final List<String> NON_JAVA_FENCES = List.of(
            "python", "py", "javascript", "js", "typescript", "ts", "html",
            "css", "sql", "c", "cpp", "c++", "csharp", "c#", "php", "kotlin",
            "swift", "go", "golang", "rust", "ruby", "shell", "bash", "sh");

    /** True only when the user named another language/framework themselves. */
    public static boolean userExplicitlyAskedNonJava(String userText) {
        if (userText == null) {
            return false;
        }
        String lowered = userText.toLowerCase();
        return EXPLICIT_NON_JAVA.stream().anyMatch(p -> p.matcher(lowered).find());
    }

    /** True when the first code block is a non-Java language. */
    public static boolean answerIsWrongLanguage(String userText, String answer) {
        if (answer == null || userExplicitlyAskedNonJava(userText)) {
            return false;
        }
        int fence = answer.indexOf("```");
        if (fence < 0) {
            return false;
        }
        int lineEnd = answer.indexOf('\n', fence);
        if (lineEnd < 0) {
            return false;
        }
        String label = answer.substring(fence + 3, lineEnd).strip().toLowerCase();
        if (!label.isEmpty()) {
            return NON_JAVA_FENCES.contains(label);
        }
        // Unlabelled first block: obvious Python shape and no Java shape.
        int blockEnd = answer.indexOf("```", lineEnd);
        String block = (blockEnd > lineEnd ? answer.substring(lineEnd, blockEnd)
                : answer.substring(lineEnd)).toLowerCase();
        boolean pythonShape = block.contains("def ") || block.contains("input(")
                || block.contains("print(f\"") || block.contains("print('")
                || block.contains("print(\"");
        boolean javaShape = block.contains("public class") || block.contains("system.out");
        return pythonShape && !javaShape;
    }

    /** Retry when a code request got a sorry/refusal, no code, or wrong language. */
    public static boolean needsCodeRetry(String userText, String answer) {
        if (!isCodeRequest(userText)) {
            return false;
        }
        if (answerIsWrongLanguage(userText, answer)) {
            return true;
        }
        if (looksLikeRefusal(answer) && !answerHasCode(answer)) {
            return true;
        }
        return !answerHasCode(answer) && answer != null && answer.strip().length() < 600;
    }
}
