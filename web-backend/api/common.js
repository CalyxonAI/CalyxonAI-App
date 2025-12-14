const { Pool } = require("pg");

function logError(err) {
  console.error("DB error:", err);
  return "DB Error";
}

function createPSQLPool(host, port, user, password, database) {
  const pool = new Pool({
    connectionString:
      "postgres://devmain:devmain%23db004%40calyxonai@localhost:5432/testdb",
  });
  return pool;
}

module.exports = {
  createPSQLPool,
  logError,
};
