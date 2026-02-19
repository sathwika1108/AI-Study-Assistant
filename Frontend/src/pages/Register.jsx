import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import API from "../services/api";

function Register() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const navigate = useNavigate();

  const handleRegister = async () => {
    if (!username || !password) {
      setError("Please fill all fields");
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

      await API.post("/register", formData, {
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
        },
      });

      navigate("/");
    } catch (err) {
      if (err.code === "ECONNABORTED") {
        setError("Request timed out. Check if backend is running.");
      } else if (!err.response) {
        setError("Cannot reach backend. Start backend server and try again.");
      } else {
        setError(err.response?.data?.detail || "Registration failed");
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
        <h2 className="logo">Create Account</h2>
        <p className="subtitle">Join AI Study Assistant 🚀</p>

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
          onClick={handleRegister}
          className="primary-btn"
          disabled={loading}
        >
          {loading ? "Creating Account..." : "Register"}
        </button>

        <p className="link-text">
          Already have an account?{" "}
          <span onClick={() => navigate("/")}>
            Login →
          </span>
        </p>
      </motion.div>
    </div>
  );
}

export default Register;
