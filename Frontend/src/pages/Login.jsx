import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import API from "../services/api";

function Login() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const navigate = useNavigate();

  const handleLogin = async () => {
    if (!username || !password) {
      setError("Please enter both username and password");
      return;
    }

    try {
      setLoading(true);
      setError("");
      const usernameClean = username.trim();
      const passwordClean = password;

      const formData = new URLSearchParams();
      formData.append("username", usernameClean);
      formData.append("password", passwordClean);

      const loginConfig = {
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
        },
        timeout: 60000,
      };

      let res;
      try {
        res = await API.post("/login", formData, loginConfig);
      } catch (firstErr) {
        // Retry once for transient backend startup/reload delays.
        res = await API.post("/login", formData, loginConfig);
      }

      localStorage.setItem("token", res.data.access_token);
      navigate("/dashboard");
    } catch (err) {
      if (err.code === "ECONNABORTED") {
        setError("Request timed out. Check if backend is running.");
      } else if (!err.response) {
        setError("Cannot reach backend. Start backend server and try again.");
      } else {
        setError(err.response?.data?.detail || "Login failed");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-wrapper">
      <motion.div
        className="auth-card"
        initial={{ opacity: 0, y: 40 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6 }}
      >
        <h2 className="logo">AI Study Assistant</h2>
        <p className="subtitle">Welcome back 👋</p>

        {error && <div className="error-box">{error}</div>}

        <input
          type="text"
          placeholder="Username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          className="input-field"
        />

        <input
          type="password"
          placeholder="Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="input-field"
        />

        <button
          onClick={handleLogin}
          className="primary-btn"
          disabled={loading}
        >
          {loading ? "Signing in..." : "Login"}
        </button>

        <p className="link-text">
          Don’t have an account?{" "}
          <span onClick={() => navigate("/register")}>
            Create Account →
          </span>
        </p>
      </motion.div>
    </div>
  );
}

export default Login;
