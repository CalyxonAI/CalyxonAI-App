const express = require("express");
const cors = require("cors");
const { Pool } = require("pg");

const app = express();

const pool = new Pool({
  connectionString:
    "postgres://devmain:devmain%23db004%40calyxonai@localhost:5432/testdb",
});

// middleware
app.use(cors());
app.use(express.json());

/**
 * GET available opportunity sectors
 */
app.get("/api/private/get_avail_oppor_sect", async (req, res) => {
  try {
    const { rows } = await pool.query(
      `SELECT opportunity_name, opportunity_id
       FROM opportunity_sectors
       WHERE min_subscription_to_unlock = 'free'`
    );

    console.log("Opportunity Sectors:", rows);

    res.json({
      success: true,
      opportunities: rows,
    });
  } catch (err) {
    console.error("DB error:", err);
    res.status(500).json({ success: false, error: "Database error" });
  }
});

const PORT = 3001;
app.listen(PORT, () => {
  console.log(`Backend running on http://localhost:${PORT}`);
});
