import React, { useEffect, useState } from "react";
import { api } from "../api.js";

// Inline: **bold** and `code`. Returns an array of React nodes. Text is escaped
// by React automatically (we build nodes, never set innerHTML).
function inline(text, keyBase) {
  const nodes = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`)/g;
  let last = 0;
  let m;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    if (m[2] != null) nodes.push(<strong key={`${keyBase}-b${i}`}>{m[2]}</strong>);
    else if (m[3] != null) nodes.push(<code key={`${keyBase}-c${i}`}>{m[3]}</code>);
    last = m.index + m[0].length;
    i++;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

// Line-based block renderer for the brief markdown (our own controlled output).
function renderMarkdown(md) {
  const lines = md.split("\n");
  const blocks = [];
  let i = 0;
  let key = 0;
  let list = null;

  const flushList = () => {
    if (list) {
      blocks.push(<ul key={`ul${key++}`}>{list}</ul>);
      list = null;
    }
  };

  while (i < lines.length) {
    const line = lines[i];

    if (line.startsWith("```")) {
      flushList();
      const buf = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]);
      i++; // skip closing fence
      blocks.push(
        <pre key={`pre${key++}`}>
          <code>{buf.join("\n")}</code>
        </pre>
      );
      continue;
    }
    if (line.startsWith("> ")) {
      flushList();
      blocks.push(
        <blockquote key={`bq${key++}`}>{inline(line.slice(2), `bq${key}`)}</blockquote>
      );
      i++;
      continue;
    }
    if (line.startsWith("## ")) {
      flushList();
      blocks.push(<h2 key={`h2${key++}`}>{inline(line.slice(3), `h2${key}`)}</h2>);
      i++;
      continue;
    }
    if (line.startsWith("# ")) {
      flushList();
      blocks.push(<h1 key={`h1${key++}`}>{inline(line.slice(2), `h1${key}`)}</h1>);
      i++;
      continue;
    }
    if (line.startsWith("- ")) {
      if (!list) list = [];
      list.push(<li key={`li${key++}`}>{inline(line.slice(2), `li${key}`)}</li>);
      i++;
      continue;
    }
    if (line.trim() === "") {
      flushList();
      i++;
      continue;
    }
    flushList();
    blocks.push(<p key={`p${key++}`}>{inline(line, `p${key}`)}</p>);
    i++;
  }
  flushList();
  return blocks;
}

export default function BriefModal({ clusterId, onClose }) {
  const [md, setMd] = useState(null);
  const [err, setErr] = useState(null);
  const [copied, setCopied] = useState(false);
  const [issued, setIssued] = useState(null); // block index once issued
  const [issuing, setIssuing] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .brief(clusterId)
      .then((r) => alive && setMd(r.brief_markdown))
      .catch((e) => alive && setErr(e.message));
    return () => {
      alive = false;
    };
  }, [clusterId]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(md || "");
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const issue = async () => {
    setIssuing(true);
    setErr(null);
    try {
      const res = await api.issueBrief(clusterId);
      setIssued(res.block.index);
    } catch (e) {
      setErr(e.message);
    } finally {
      setIssuing(false);
    }
  };

  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Cluster brief">
        <div className="modal-head">
          <h2>Cluster brief</h2>
          <button className="close" style={{ marginLeft: "auto" }} onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <div className="modal-body">
          {err ? (
            <div className="error">{err}</div>
          ) : md == null ? (
            <div className="empty">
              <div className="spinner" />
              Generating brief…
            </div>
          ) : (
            <div className="md">{renderMarkdown(md)}</div>
          )}
        </div>
        <div className="modal-foot" style={{ justifyContent: "space-between" }}>
          <span style={{ fontSize: 12, color: "var(--ink-faint)", alignSelf: "center" }}>
            {issued != null
              ? `Issued → recorded as ledger block #${issued}`
              : "Preview — not yet recorded to the audit ledger"}
          </span>
          <div className="btn-row" style={{ flex: "unset" }}>
            <button className="btn" onClick={copy} disabled={!md}>
              {copied ? "Copied ✓" : "Copy"}
            </button>
            <button
              className="btn btn-primary"
              onClick={issue}
              disabled={!md || issuing || issued != null}
              title="Formally issue this brief and record it in the tamper-evident ledger"
            >
              {issued != null ? "Recorded ✓" : issuing ? "Issuing…" : "Issue + record"}
            </button>
            <button className="btn" onClick={onClose}>
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
