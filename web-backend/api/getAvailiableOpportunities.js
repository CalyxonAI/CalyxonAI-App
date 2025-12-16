async function getAvailiableOpportunities(pool) {
  try {
    const { rows } = await pool.query(
      `SELECT opportunity_name, opportunity_id
   FROM opportunity_sectors
   WHERE min_subscription_to_unlock = 'free'`
    );
    return {
      status: 200,
      body: { success: true, body: { opportunities: rows } },
    };
  } catch (err) {
    let returnError = common.logError(err);
    return {
      status: 500,
      body: {
        success: false,
        body: { errorCode: returnError.Code, error: returnError.body },
      },
    };
  }
}

module.exports = {
  getAvailiableOpportunities,
};
