common = require("../common/common.js");

async function getAvailiableOpportunities(
  pool,
  availOpporTableName,
  availOpporTableCols,
  reqID
) {
  try {
    const { rows } = await pool.query(
      `SELECT ${availOpporTableCols.category_name}, ${availOpporTableCols.category_id}}
      FROM ${availOpporTableName}
      WHERE ${availOpporTableCols.min_subscription_to_unlock} = 'free'`
    );

    return {
      status: 200,
      body: { success: true, body: { opportunities: rows } },
    };
  } catch (err) {
    return common.handleError("database", err);
  }
}

module.exports = {
  getAvailiableOpportunities,
};
