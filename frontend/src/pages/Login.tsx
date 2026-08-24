import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, saveToken } from "../api/client";
import type { TokenResponse } from "../types";
import styles from "./Login.module.css";

// Self-registration was removed 2026-08-06 (cloud migration) — the app
// spends real API credits on every use, so open signup would let anyone
// who finds the URL run up real charges. Accounts are created directly by
// Joe (scripts/create_user.py) instead. See internal design notes (not in this public copy).
export default function Login() {
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const form = new FormData();
      form.append("username", username);
      form.append("password", password);
      const res = await api.postForm<TokenResponse>("/auth/login", form);
      saveToken(res.access_token);
      navigate("/");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className={styles.container}>
      <div className={styles.card}>
        <h1 className={styles.title}>Job Pipeline</h1>
        <form onSubmit={handleSubmit} className={styles.form}>
          <label className={styles.label}>
            Username
            <input
              className={styles.input}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              autoFocus
            />
          </label>
          <label className={styles.label}>
            Password
            <input
              className={styles.input}
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          {error && <p className={styles.error}>{error}</p>}
          <button className={styles.submit} type="submit" disabled={loading}>
            {loading ? "..." : "Sign in"}
          </button>
        </form>
      </div>
    </div>
  );
}
