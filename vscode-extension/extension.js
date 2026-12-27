const vscode = require("vscode");

function activate(context) {
  const output = vscode.window.createOutputChannel("AI Code Assistant");
  const command = vscode.commands.registerCommand("aiCodeAssistant.ask", async () => {
    const editor = vscode.window.activeTextEditor;
    const selected = editor && !editor.selection.isEmpty
      ? editor.document.getText(editor.selection)
      : "";
    const question = await vscode.window.showInputBox({
      prompt: "Ask AI Code Assistant",
      placeHolder: "Explain this code"
    });
    if (!question) return;
    const message = selected ? `${question}\n\nSelected code:\n${selected}` : question;
    output.show(true);
    output.appendLine(`You: ${question}`);
    output.appendLine("Assistant: thinking...");
    try {
      const response = await fetch("http://127.0.0.1:8000/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message })
      });
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      const data = await response.json();
      output.appendLine(data.response || "No answer received.");
    } catch (error) {
      output.appendLine("Could not reach AI Code Assistant. Start the local server first.");
      output.appendLine(String(error.message || error));
    }
  });
  context.subscriptions.push(command, output);
}

function deactivate() {}

module.exports = { activate, deactivate };
