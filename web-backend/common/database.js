const { Pool } = require("pg");

function createPSQLPool(host, port, user, password, database) {
  console.log(host, port, user, password, database);
  const pool = new Pool({
    user: user,
    host: host,
    database: database,
    password: password,
    port: port,
    // connectionString:      "postgres://devmain:devmain%23db004%40calyxonai@localhost:5432/testdb"
  });
  return pool;
}

async function runQuery(pgPool, query, args = undefined) {
  const result = args
    ? await pgPool.query(query, args)
    : await pgPool.query(query);

  return result.rows;
}

async function addRowToTable(pgPool, tableName, columns = undefined, values) {
  if (!columns) {
    const rows = await runQuery(
      pgPool,
      `
      SELECT column_name
      FROM information_schema.columns
      WHERE table_name = $1
      ORDER BY ordinal_position
      `,
      [tableName]
    );
    columns = rows.map((r) => r.column_name);
  }

  const placeholders = values.map((_, i) => `$${i + 1}`).join(", ");

  const query = `
    INSERT INTO ${tableName} (${columns.join(", ")})
    VALUES (${placeholders})
    RETURNING *
  `;

  await runQuery(pgPool, query, values);
}

module.exports = {
  createPSQLPool,
  addRowToTable,
  runQuery,
};
