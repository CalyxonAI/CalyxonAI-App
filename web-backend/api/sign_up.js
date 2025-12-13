const express = require("express");
const cors = require("cors");
const app = express();
// middleware
app.use(cors());
app.use(express.json());
/**
 * GET available opportunity sectors
 */
app.post("/api/private/sign_up_user", async (req, res) => {
  try {
    const { name, email, company, website, categories } = req.body;
    console.log("Received signup data:", {
      name,
      email,
      company,
      website,
      categories,
    });
    res.json({ success: true, message: "User signed up successfully" });
  } catch (err) {
    console.error("DB error:", err);
    res.status(500).json({ success: false, error: "Database error" });
  }
});

const PORT = 3001;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
