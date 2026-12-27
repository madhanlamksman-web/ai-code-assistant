import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

function App() {
  const [tab, setTab] = useState("chat");
  const [message, setMessage] = useState("");
  const [answer, setAnswer] = useState("");
  const [task, setTask] = useState("");
  const [agentLog, setAgentLog] = useState("");
  const [files, setFiles] = useState([]);
  const [file, setFile] = useState("");
  const [instruction, setInstruction] = useState("");
  const [diff, setDiff] = useState("");
  const [suggestionId, setSuggestionId] = useState(null);
  const [status, setStatus] = useState("");

  useEffect(() => {
    fetch("/project-files").then(r => r.json()).then(data => {
      setFiles(data.files || []);
      setFile((data.files || [])[0] || "");
    }).catch(() => {});
  }, []);

  async function ask(event) {
    event.preventDefault();
    setAnswer("Thinking...");
    const response = await fetch("/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message })
    });
    const data = await response.json();
    setAnswer(data.response || "No answer received.");
  }

  async function runAgent(event) {
    event.preventDefault();
    setAgentLog("Running agent...");
    const response = await fetch("/agent/run", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task })
    });
    setAgentLog(await response.text());
  }

  async function suggest(event) {
    event.preventDefault();
    const response = await fetch("/suggest-change", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file, instruction })
    });
    const data = await response.json();
    if (!response.ok) { setStatus(data.detail || "Suggestion failed."); return; }
    setSuggestionId(data.suggestion_id);
    setDiff(data.diff || "No content changes.");
    setStatus(`Suggested change for ${data.file}`);
  }

  async function decide(path) {
    const response = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ suggestion_id: suggestionId })
    });
    const data = await response.json();
    setStatus(response.ok ? `Done: ${data.status}` : (data.detail || "Failed."));
  }

  return <main>
    <h1>AI Code Assistant</h1>
    <nav>{["chat", "agent", "edit"].map(name =>
      <button key={name} className={tab === name ? "active" : ""} onClick={() => setTab(name)}>
        {name === "edit" ? "Edit file" : name[0].toUpperCase() + name.slice(1)}
      </button>)}</nav>
    {tab === "chat" && <section><form onSubmit={ask}>
      <input value={message} onChange={e => setMessage(e.target.value)} required />
      <button>Send</button></form><pre>{answer}</pre></section>}
    {tab === "agent" && <section><p>Agent writes only inside workspace/.</p><form onSubmit={runAgent}>
      <input value={task} onChange={e => setTask(e.target.value)} required />
      <button>Run agent</button></form><pre>{agentLog}</pre></section>}
    {tab === "edit" && <section><form onSubmit={suggest} className="stack">
      <select value={file} onChange={e => setFile(e.target.value)}>
        {files.map(name => <option key={name}>{name}</option>)}
      </select>
      <textarea value={instruction} onChange={e => setInstruction(e.target.value)} required />
      <button>Suggest change</button></form>
      <pre>{diff}</pre><p>{status}</p>
      {suggestionId && <div className="row">
        <button onClick={() => decide("/approve-change")}>Approve</button>
        <button onClick={() => decide("/reject-change")}>Reject</button>
      </div>}</section>}
  </main>;
}

createRoot(document.getElementById("root")).render(<App />);
