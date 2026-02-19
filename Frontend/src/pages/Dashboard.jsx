import { useEffect, useMemo, useRef, useState } from "react";
import {
  FaUpload,
  FaQuestion,
  FaChartBar,
  FaSignOutAlt,
  FaFileAlt,
  FaHistory,
  FaGlobe,
} from "react-icons/fa";
import { motion } from "framer-motion";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import SpeechRecognition, { useSpeechRecognition } from "react-speech-recognition";
import API from "../services/api";
import { useNavigate } from "react-router-dom";

const REQUEST_TIMEOUT_MS = 180000;

function WikiQuizCard({ item, index, revealAnswer, selectedAnswer, onSelect }) {
  return (
    <div className="quiz-card">
      <h4>Q{index + 1}. {item.question}</h4>
      <div className="option-grid">
        {item.options.map((opt) => {
          const isSelected = selectedAnswer === opt;
          const isCorrect = revealAnswer && opt === item.answer;
          const isWrongSelected = revealAnswer && isSelected && opt !== item.answer;
          return (
            <button
              key={opt}
              className={`option-btn ${isSelected ? "selected" : ""} ${isCorrect ? "correct" : ""} ${isWrongSelected ? "wrong" : ""}`}
              onClick={() => onSelect(opt)}
              disabled={revealAnswer}
            >
              {opt}
            </button>
          );
        })}
      </div>
      <p className="meta-row">
        <span className="badge">{item.difficulty}</span>
        {revealAnswer && <span>{item.explanation}</span>}
      </p>
    </div>
  );
}

function WikiDetailsModal({ data, open, onClose }) {
  if (!open || !data) return null;
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-body" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>{data.title}</h3>
          <button onClick={onClose}>Close</button>
        </div>
        <p className="small-text">{data.url}</p>
        <p>{data.summary}</p>

        <h4>Related Topics</h4>
        <div className="chip-wrap">
          {data.related_topics?.map((topic) => (
            <span key={topic} className="chip">{topic}</span>
          ))}
        </div>

        <h4>Quiz</h4>
        <div className="quiz-list">
          {data.quiz?.map((q, i) => (
            <div className="quiz-card" key={`${q.question}-${i}`}>
              <h5>Q{i + 1}. {q.question}</h5>
              <ul>
                {q.options.map((opt) => <li key={opt}>{opt}</li>)}
              </ul>
              <p><strong>Answer:</strong> {q.answer}</p>
              <p><strong>Difficulty:</strong> {q.difficulty}</p>
              <p><strong>Explanation:</strong> {q.explanation}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function Dashboard() {
  const navigate = useNavigate();
  const typingInterval = useRef(null);

  const [activeTab, setActiveTab] = useState("upload");

  const [file, setFile] = useState(null);
  const [uploadedFileName, setUploadedFileName] = useState("");
  const [fileUploaded, setFileUploaded] = useState(false);

  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [summary, setSummary] = useState("");
  const [progress, setProgress] = useState(null);

  const [uploadLoading, setUploadLoading] = useState(false);
  const [askLoading, setAskLoading] = useState(false);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [quizLoading, setQuizLoading] = useState(false);
  const [progressLoading, setProgressLoading] = useState(false);

  const [error, setError] = useState("");

  const { transcript, listening, resetTranscript } = useSpeechRecognition();

  const [questionCount, setQuestionCount] = useState(5);
  const [difficulty, setDifficulty] = useState("medium");

  const [quizStarted, setQuizStarted] = useState(false);
  const [quizFinished, setQuizFinished] = useState(false);
  const [questions, setQuestions] = useState([]);
  const [currentQuestionIndex, setCurrentQuestionIndex] = useState(0);
  const [selectedOption, setSelectedOption] = useState("");
  const [userAnswers, setUserAnswers] = useState([]);
  const [timeLeft, setTimeLeft] = useState(0);

  const [wikiPayload, setWikiPayload] = useState({
    url: "",
    question_count: 8,
    use_cache: false,
    save_raw_html: true,
  });
  const [wikiLoading, setWikiLoading] = useState(false);
  const [wikiGenerated, setWikiGenerated] = useState(null);
  const [wikiHistoryLoading, setWikiHistoryLoading] = useState(false);
  const [wikiHistory, setWikiHistory] = useState([]);
  const [wikiDetailsOpen, setWikiDetailsOpen] = useState(false);
  const [wikiDetailsData, setWikiDetailsData] = useState(null);
  const [wikiRuntime, setWikiRuntime] = useState(null);
  const [wikiTakeMode, setWikiTakeMode] = useState(false);
  const [wikiAnswers, setWikiAnswers] = useState({});
  const [wikiSubmitted, setWikiSubmitted] = useState(false);

  const wikiScore = useMemo(() => {
    if (!wikiGenerated?.quiz || !wikiSubmitted) return 0;
    return wikiGenerated.quiz.reduce((acc, q, i) => acc + (wikiAnswers[i] === q.answer ? 1 : 0), 0);
  }, [wikiGenerated, wikiAnswers, wikiSubmitted]);

  useEffect(() => {
    if (transcript) setQuestion(transcript);
  }, [transcript]);

  useEffect(() => {
    if (!quizStarted) return;
    if (timeLeft <= 0) {
      finishQuiz();
      return;
    }
    const timer = setInterval(() => setTimeLeft((prev) => prev - 1), 1000);
    return () => clearInterval(timer);
  }, [quizStarted, timeLeft]);

  useEffect(() => {
    return () => clearInterval(typingInterval.current);
  }, []);

  useEffect(() => {
    if (activeTab === "wikiHistory") loadWikiHistory();
  }, [activeTab]);

  useEffect(() => {
    const loadRuntime = async () => {
      try {
        const res = await API.get("/wiki-quizzes/runtime");
        setWikiRuntime(res.data);
      } catch {
        setWikiRuntime(null);
      }
    };
    loadRuntime();
  }, []);

  const getApiErrorDetail = (err, fallback) => err?.response?.data?.detail || fallback;

  const logout = () => {
    localStorage.removeItem("token");
    navigate("/");
  };

  const formatTime = (seconds) => {
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return `${m}:${s < 10 ? "0" : ""}${s}`;
  };

  const typeWriter = (text) => {
    let i = 0;
    setAnswer("");
    clearInterval(typingInterval.current);
    typingInterval.current = setInterval(() => {
      setAnswer((prev) => prev + text.charAt(i));
      i += 1;
      if (i >= text.length) clearInterval(typingInterval.current);
    }, 8);
  };

  const uploadPDF = async () => {
    if (!file) return alert("Select a PDF first");
    try {
      setUploadLoading(true);
      setError("");
      const formData = new FormData();
      formData.append("file", file);
      const res = await API.post("/upload-pdf", formData, { timeout: REQUEST_TIMEOUT_MS });
      setUploadedFileName(res.data.filename);
      setFileUploaded(true);
    } catch (err) {
      setError(getApiErrorDetail(err, "Upload failed"));
    } finally {
      setUploadLoading(false);
    }
  };

  const askQuestion = async () => {
    if (!fileUploaded) return alert("Upload document first");
    if (!question.trim()) return;
    try {
      setAskLoading(true);
      setError("");
      const formData = new FormData();
      formData.append("question", question);
      const res = await API.post("/ask", formData, { timeout: REQUEST_TIMEOUT_MS });
      typeWriter(res.data.answer);
      resetTranscript();
    } catch (err) {
      setError(getApiErrorDetail(err, "Ask failed"));
    } finally {
      setAskLoading(false);
    }
  };

  const generateSummary = async () => {
    if (!fileUploaded) return alert("Upload document first");
    try {
      setSummaryLoading(true);
      setError("");
      const res = await API.post("/summary", null, { timeout: REQUEST_TIMEOUT_MS });
      setSummary(res.data.summary);
    } catch (err) {
      setError(getApiErrorDetail(err, "Summary failed"));
    } finally {
      setSummaryLoading(false);
    }
  };

  const startQuiz = async () => {
    if (!fileUploaded) return alert("Upload document first");
    try {
      setQuizLoading(true);
      setError("");
      const res = await API.post(`/quiz?level=${difficulty}&count=${questionCount}`, null, { timeout: REQUEST_TIMEOUT_MS });
      if (!res.data?.questions?.length) {
        setError("No questions generated");
        return;
      }
      setQuestions(res.data.questions);
      setQuizStarted(true);
      setQuizFinished(false);
      setCurrentQuestionIndex(0);
      setUserAnswers([]);
      setSelectedOption("");
      setTimeLeft(questionCount * 60);
    } catch (err) {
      setError(getApiErrorDetail(err, "Quiz generation failed"));
    } finally {
      setQuizLoading(false);
    }
  };

  const submitAnswer = () => {
    if (!selectedOption) return;
    const current = questions[currentQuestionIndex];
    if (!current) return;
    const isCorrect = selectedOption === current.answer;
    const updated = [...userAnswers, { question: current.question, selected: selectedOption, correct: current.answer, isCorrect }];
    setUserAnswers(updated);
    setSelectedOption("");
    if (currentQuestionIndex + 1 < questions.length) setCurrentQuestionIndex((prev) => prev + 1);
    else finishQuiz(updated);
  };

  const finishQuiz = async (answersParam) => {
    const finalAnswers = answersParam || userAnswers;
    setQuizStarted(false);
    setQuizFinished(true);
    const correctAnswersCount = finalAnswers.filter((a) => a.isCorrect).length;
    try {
      const formData = new FormData();
      formData.append("level", difficulty);
      formData.append("score", correctAnswersCount);
      formData.append("total", questions.length);
      await API.post("/save-score", formData);
    } catch {
      // no-op
    }
  };

  const resetQuiz = () => {
    setQuizStarted(false);
    setQuizFinished(false);
    setQuestions([]);
    setCurrentQuestionIndex(0);
    setSelectedOption("");
    setUserAnswers([]);
    setTimeLeft(0);
  };

  const getProgress = async () => {
    try {
      setProgressLoading(true);
      setError("");
      const res = await API.get("/progress");
      setProgress(res.data);
    } catch (err) {
      setError(getApiErrorDetail(err, "Progress failed"));
    } finally {
      setProgressLoading(false);
    }
  };

  const toggleListening = () => {
    if (listening) SpeechRecognition.stopListening();
    else {
      resetTranscript();
      SpeechRecognition.startListening({ continuous: false, language: "en-US" });
    }
  };

  const loadWikiHistory = async () => {
    try {
      setWikiHistoryLoading(true);
      setError("");
      const res = await API.get("/wiki-quizzes/history");
      setWikiHistory(res.data.items || []);
    } catch (err) {
      setError(getApiErrorDetail(err, "Failed to load wiki history"));
    } finally {
      setWikiHistoryLoading(false);
    }
  };

  const generateWikiQuiz = async () => {
    try {
      setWikiLoading(true);
      setError("");
      setWikiGenerated(null);
      setWikiTakeMode(false);
      setWikiSubmitted(false);
      setWikiAnswers({});
      const res = await API.post("/wiki-quizzes/generate", wikiPayload, { timeout: REQUEST_TIMEOUT_MS });
      setWikiGenerated(res.data);
    } catch (err) {
      setError(getApiErrorDetail(err, "Failed to generate wiki quiz"));
    } finally {
      setWikiLoading(false);
    }
  };

  const loadWikiDetails = async (id) => {
    try {
      const res = await API.get(`/wiki-quizzes/${id}`);
      setWikiDetailsData(res.data);
      setWikiDetailsOpen(true);
    } catch (err) {
      setError(getApiErrorDetail(err, "Failed to load wiki details"));
    }
  };

  const correctAnswers = userAnswers.filter((a) => a.isCorrect).length;
  const accuracy = questions.length > 0 ? Math.round((correctAnswers / questions.length) * 100) : 0;

  const progressHistoryData = (progress?.history || []).map((attempt, index) => ({
    attempt: `#${index + 1}`,
    level: attempt.level,
    score: Number(attempt.score) || 0,
    total: Number(attempt.total) || 0,
    accuracyValue: Number.parseFloat(String(attempt.accuracy || "0").replace("%", "")) || 0,
  }));

  return (
    <div className="dashboard-wrapper">
      <aside className="sidebar">
        <h3>AI STUDY ASSISTANT</h3>
        <div className="sidebar-menu">
          {[
            ["upload", <FaUpload />, "Upload"],
            ["ask", <FaQuestion />, "Ask"],
            ["summary", <FaFileAlt />, "Summary"],
            ["quiz", <FaQuestion />, "Quiz"],
            ["progress", <FaChartBar />, "Progress"],
            ["wikiGenerate", <FaGlobe />, "Wiki Generate"],
            ["wikiHistory", <FaHistory />, "Wiki History"],
          ].map(([key, icon, label]) => (
            <div key={key} onClick={() => setActiveTab(key)} className={`menu-item ${activeTab === key ? "active" : ""}`}>
              {icon} {label}
            </div>
          ))}
        </div>
        <button className="logout-btn" onClick={logout}><FaSignOutAlt /> Logout</button>
      </aside>

      <main className="main-area">
        <h2>{activeTab.toUpperCase()}</h2>
        {error && <div className="error-box">{error}</div>}

        {activeTab === "upload" && (
          <motion.div className="card">
            {!fileUploaded ? (
              <>
                <input type="file" onChange={(e) => setFile(e.target.files[0])} />
                <button onClick={uploadPDF} disabled={uploadLoading}>{uploadLoading ? "Processing..." : "Upload PDF"}</button>
              </>
            ) : (
              <div>
                <h4>{uploadedFileName}</h4>
                <p className="success-text">Processed Successfully</p>
                <button onClick={() => { setFileUploaded(false); setUploadedFileName(""); }}>Upload New File</button>
              </div>
            )}
          </motion.div>
        )}

        {activeTab === "ask" && (
          <motion.div className="card">
            <input placeholder="Ask question..." value={question} onChange={(e) => setQuestion(e.target.value)} />
            <div className="button-row">
              <button onClick={askQuestion} disabled={askLoading}>{askLoading ? "Thinking..." : "Ask"}</button>
              <button onClick={toggleListening}>{listening ? "Stop" : "Voice"}</button>
            </div>
            <div className="answer-box">{answer}</div>
          </motion.div>
        )}

        {activeTab === "summary" && (
          <motion.div className="card">
            <button onClick={generateSummary} disabled={summaryLoading}>{summaryLoading ? "Generating..." : "Generate Summary"}</button>
            <div className="answer-box">{summary}</div>
          </motion.div>
        )}

        {activeTab === "quiz" && (
          <motion.div className="card">
            {!quizStarted && !quizFinished && (
              <div>
                <h3>Configure Exam</h3>
                <label>Number of Questions</label>
                <select value={questionCount} onChange={(e) => setQuestionCount(Number(e.target.value))}>
                  <option value={5}>5</option>
                  <option value={10}>10</option>
                  <option value={15}>15</option>
                </select>
                <label>Difficulty</label>
                <select value={difficulty} onChange={(e) => setDifficulty(e.target.value)}>
                  <option value="easy">Easy</option>
                  <option value="medium">Medium</option>
                  <option value="hard">Hard</option>
                </select>
                <button onClick={startQuiz} disabled={quizLoading}>{quizLoading ? "Starting..." : "Start Exam"}</button>
              </div>
            )}

            {quizStarted && questions.length > 0 && (
              <div>
                <h4>Question {currentQuestionIndex + 1} / {questions.length}</h4>
                <p>{questions[currentQuestionIndex].question}</p>
                {questions[currentQuestionIndex].options.map((opt) => (
                  <button key={opt} className={selectedOption === opt ? "option-selected" : ""} onClick={() => setSelectedOption(opt)}>
                    {opt}
                  </button>
                ))}
                <button onClick={submitAnswer} disabled={!selectedOption}>Submit Answer</button>
                <div>Time Left: {formatTime(timeLeft)}</div>
              </div>
            )}

            {quizFinished && (
              <div>
                <h3>Exam Completed</h3>
                <p>Final Score: {correctAnswers} / {questions.length}</p>
                <p>Accuracy: {accuracy}%</p>
                {userAnswers.map((item, index) => (
                  <div key={index} className="review-item">
                    <p><strong>Q:</strong> {item.question}</p>
                    <p>Your Answer: {item.selected}</p>
                    <p>Correct: {item.correct}</p>
                  </div>
                ))}
                <button onClick={resetQuiz}>Start New Exam</button>
              </div>
            )}
          </motion.div>
        )}

        {activeTab === "progress" && (
          <motion.div className="card">
            <button onClick={getProgress} disabled={progressLoading}>{progressLoading ? "Loading..." : "Load Progress"}</button>
            {progress && progress.history?.length > 0 && (
              <>
                <h4>Total Attempts: {progress.total_attempts}</h4>
                <h4>Avg Accuracy: {progress.average_accuracy}</h4>
                <div style={{ width: "100%", height: 320, marginTop: 14 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={progressHistoryData} margin={{ top: 10, right: 16, left: 8, bottom: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="attempt" />
                      <YAxis domain={[0, 100]} tickFormatter={(value) => `${value}%`} />
                      <Tooltip formatter={(value) => [`${value}%`, "Accuracy"]} />
                      <Bar dataKey="accuracyValue" fill="#2563eb" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </>
            )}
          </motion.div>
        )}

        {activeTab === "wikiGenerate" && (
          <motion.div className="card">
            <h3>Wikipedia Quiz Generator (Strong Mode)</h3>
            <p className="small-text">Model: {wikiRuntime?.selected_model || "Detecting"} | Mode: {wikiRuntime?.speed_mode || "quality"}</p>
            <div className="wiki-inline-form">
              <input
                type="url"
                placeholder="https://en.wikipedia.org/wiki/Alan_Turing"
                value={wikiPayload.url}
                onChange={(e) => setWikiPayload((p) => ({ ...p, url: e.target.value }))}
              />
              <select
                value={wikiPayload.question_count}
                onChange={(e) => setWikiPayload((p) => ({ ...p, question_count: Number(e.target.value) }))}
              >
                {[5, 6, 7, 8, 9, 10].map((n) => <option key={n} value={n}>{n} questions</option>)}
              </select>
              <label>
                <input
                  type="checkbox"
                  checked={wikiPayload.use_cache}
                  onChange={(e) => setWikiPayload((p) => ({ ...p, use_cache: e.target.checked }))}
                />
                Use cache
              </label>
              <button onClick={generateWikiQuiz} disabled={wikiLoading || !wikiPayload.url.trim()}>{wikiLoading ? "Generating..." : "Generate Wiki Quiz"}</button>
            </div>

            {wikiGenerated && (
              <div className="result-block">
                <h2>{wikiGenerated.title}</h2>
                <p className="small-text">{wikiGenerated.url}</p>
                <p>{wikiGenerated.summary}</p>
                <div className="chip-wrap">
                  {wikiGenerated.related_topics?.map((topic) => <span key={topic} className="chip">{topic}</span>)}
                </div>

                <div className="take-quiz-row">
                  <label>
                    <input
                      type="checkbox"
                      checked={wikiTakeMode}
                      onChange={(e) => {
                        setWikiTakeMode(e.target.checked);
                        setWikiAnswers({});
                        setWikiSubmitted(false);
                      }}
                    />
                    Take Quiz mode
                  </label>
                  {wikiTakeMode && (
                    <button onClick={() => setWikiSubmitted(true)} disabled={wikiSubmitted}>
                      {wikiSubmitted ? "Submitted" : "Submit Answers"}
                    </button>
                  )}
                </div>

                {wikiSubmitted && <div className="score-box">Score: {wikiScore} / {wikiGenerated.quiz.length}</div>}

                <div className="quiz-list">
                  {wikiGenerated.quiz?.map((q, i) => (
                    <WikiQuizCard
                      key={`${q.question}-${i}`}
                      item={q}
                      index={i}
                      revealAnswer={!wikiTakeMode || wikiSubmitted}
                      selectedAnswer={wikiAnswers[i]}
                      onSelect={(opt) => setWikiAnswers((p) => ({ ...p, [i]: opt }))}
                    />
                  ))}
                </div>
              </div>
            )}
          </motion.div>
        )}

        {activeTab === "wikiHistory" && (
          <motion.div className="card">
            <div className="history-head">
              <h3>Wikipedia Quiz History</h3>
              <button onClick={loadWikiHistory} disabled={wikiHistoryLoading}>{wikiHistoryLoading ? "Refreshing..." : "Refresh"}</button>
            </div>
            <table className="history-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Title</th>
                  <th>URL</th>
                  <th>Questions</th>
                  <th>Created</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {wikiHistory.map((row) => (
                  <tr key={row.id}>
                    <td>{row.id}</td>
                    <td>{row.title}</td>
                    <td className="truncate">{row.url}</td>
                    <td>{row.question_count}</td>
                    <td>{new Date(row.created_at).toLocaleString()}</td>
                    <td><button onClick={() => loadWikiDetails(row.id)}>Details</button></td>
                  </tr>
                ))}
                {!wikiHistoryLoading && wikiHistory.length === 0 && <tr><td colSpan={6}>No history yet.</td></tr>}
              </tbody>
            </table>
          </motion.div>
        )}

        <WikiDetailsModal open={wikiDetailsOpen} data={wikiDetailsData} onClose={() => setWikiDetailsOpen(false)} />
      </main>
    </div>
  );
}

export default Dashboard;
