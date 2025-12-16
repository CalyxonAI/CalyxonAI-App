async function getAvailiableOpportunities(pool, reqID) {
  try {
    const { rows } = await pool.query(
      `SELECT opportunity_name, opportunity_id
   FROM opportunity_sectors
   WHERE min_subscription_to_unlock = 'free'`
    );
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
