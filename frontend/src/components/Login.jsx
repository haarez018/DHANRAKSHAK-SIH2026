import React, { useEffect, useState } from "react";
import { api, setToken } from "../api.js";

export default function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [demo, setDemo] = useState([]);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.demoCredentials().then((d) => setDemo(d.accounts)).catch(() => {});
  }, []);

  const submit = async (e) => {
    e && e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const r = await api.login(username, password);
      setToken(r.token);
      onLogin({ username: r.username, role: r.role });
    } catch (e2) {
      setErr("Invalid username or password");
    } finally {
      setBusy(false);
    }
  };

  const quick = (u, p) => {
    setUsername(u);
    setPassword(p);
  };

  return (
    <div className="login-screen">
      <div className="login-card">
        <div className="login-brand">
          <span className="glyph">◆</span> DHANRAKSHAK
        </div>
        <div className="login-sub">Secure interface · sign in to continue</div>

        <form onSubmit={submit} className="login-form">
          <label>
            Username
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus
                   autoComplete="username" />
          </label>
          <label>
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                   autoComplete="current-password" />
          </label>
          {err && <div className="error">{err}</div>}
          <button className="btn btn-primary" type="submit" disabled={busy || !username || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>

        <div className="login-demo">
          <div className="login-demo-title">Demo accounts (click to fill)</div>
          {demo.map((a) => (
            <button key={a.username} className="demo-cred" onClick={() => quick(a.username, a.password)}>
              <span className="demo-role">{a.role}</span>
              <span className="demo-up">{a.username} / {a.password}</span>
            </button>
          ))}
        </div>

        <div className="login-note">
          ⚠️ Demonstration-grade access control — passwords are hashed (PBKDF2). Production
          hardening (SSO, secrets vault, rate-limiting) is a deployment integration point.
        </div>
      </div>
    </div>
  );
}
