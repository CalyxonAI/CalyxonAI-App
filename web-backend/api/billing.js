const crypto = require("crypto");
const jwt = require("jsonwebtoken");
const common = require("../common/common.js");

const STRIPE_API_VERSION = "2026-02-25.clover";

let stripeTablesReady = false;
const ACTIVE_SUBSCRIPTION_STATUSES = new Set(["active", "trialing"]);

function appendSessionId(url) {
  if (!url) return url;
  if (url.includes("session_id=")) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}session_id={CHECKOUT_SESSION_ID}`;
}

function serializeStripeParams(obj, prefix = "") {
  let pairs = [];

  Object.entries(obj || {}).forEach(([key, value]) => {
    if (value === undefined || value === null) return;
    const fullKey = prefix ? `${prefix}[${key}]` : key;

    if (Array.isArray(value)) {
      value.forEach((item, index) => {
        if (item === undefined || item === null) return;
        if (typeof item === "object") {
          pairs = pairs.concat(serializeStripeParams(item, `${fullKey}[${index}]`));
        } else {
          pairs.push([`${fullKey}[${index}]`, item]);
        }
      });
      return;
    }

    if (typeof value === "object") {
      pairs = pairs.concat(serializeStripeParams(value, fullKey));
      return;
    }

    pairs.push([fullKey, value]);
  });

  return pairs;
}

function toFormBody(params) {
  const pairs = serializeStripeParams(params);
  return pairs
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`)
    .join("&");
}

async function stripeRequest(secretKey, endpoint, params) {
  const response = await fetch(`https://api.stripe.com/v1/${endpoint}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${secretKey}`,
      "Content-Type": "application/x-www-form-urlencoded",
      "Stripe-Version": STRIPE_API_VERSION,
    },
    body: toFormBody(params),
  });

  const data = await response.json();
  if (!response.ok) {
    throw new Error(data?.error?.message || "Stripe request failed");
  }
  return data;
}

async function ensureStripeTables(pgPool) {
  if (stripeTablesReady) return;

  await common.runQuery(
    pgPool,
    `
    CREATE TABLE IF NOT EXISTS stripe_subscriptions (
      id SERIAL PRIMARY KEY,
      auth0_id TEXT,
      email TEXT,
      stripe_customer_id TEXT,
      stripe_subscription_id TEXT UNIQUE,
      stripe_checkout_session_id TEXT UNIQUE,
      status TEXT,
      price_id TEXT,
      plan_interval TEXT,
      plan_name TEXT,
      subscription_start_date TIMESTAMPTZ,
      current_period_end TIMESTAMPTZ,
      created_at TIMESTAMPTZ DEFAULT NOW(),
      updated_at TIMESTAMPTZ DEFAULT NOW()
    )
    `,
  );

  await common.runQuery(
    pgPool,
    `
    ALTER TABLE stripe_subscriptions
    ADD COLUMN IF NOT EXISTS plan_name TEXT
    `,
  );

  await common.runQuery(
    pgPool,
    `
    ALTER TABLE stripe_subscriptions
    ADD COLUMN IF NOT EXISTS subscription_start_date TIMESTAMPTZ
    `,
  );

  stripeTablesReady = true;
}

async function getAuthenticatedUser(
  sessionToken,
  sessionSecret,
  pgPool,
  usersTableName,
  usersTableCols,
) {
  if (!sessionToken) return null;

  try {
    const decoded = jwt.verify(sessionToken, sessionSecret);
    const auth0Id = decoded.auth0_id;

    const rows = await common.runQuery(
      pgPool,
      `SELECT * FROM ${usersTableName} WHERE ${usersTableCols.auth0_id} = $1`,
      [auth0Id],
    );

    if (!rows.length) return null;
    return rows[0];
  } catch (err) {
    return null;
  }
}

async function upsertStripeSubscription(pgPool, lookupField, lookupValue, data) {
  if (!lookupValue) return;

  const cleaned = Object.fromEntries(
    Object.entries(data || {}).filter(
      ([, value]) => value !== undefined && value !== null,
    ),
  );

  const columns = [lookupField, ...Object.keys(cleaned)];
  const values = [lookupValue, ...Object.values(cleaned)];
  const placeholders = values.map((_, i) => `$${i + 1}`).join(", ");

  const updates = Object.keys(cleaned)
    .map((col) => `${col} = EXCLUDED.${col}`)
    .join(", ");

  const updateSql = updates ? `${updates}, updated_at = NOW()` : "updated_at = NOW()";

  await common.runQuery(
    pgPool,
    `
    INSERT INTO stripe_subscriptions (${columns.join(", ")})
    VALUES (${placeholders})
    ON CONFLICT (${lookupField})
    DO UPDATE SET ${updateSql}
    `,
    values,
  );
}

function normalizePlanInterval(interval) {
  if (!interval) return null;
  if (interval === "month") return "monthly";
  if (interval === "year") return "annual";
  return interval;
}

function calculateEndDateFromPlan(planInterval, baseDate = new Date()) {
  if (!planInterval) return null;
  const date = new Date(baseDate);
  if (planInterval === "monthly") {
    date.setMonth(date.getMonth() + 1);
    return date;
  }
  if (planInterval === "annual") {
    date.setFullYear(date.getFullYear() + 1);
    return date;
  }
  return null;
}

async function updateUserSubscription(
  pgPool,
  usersTableName,
  usersTableCols,
  auth0Id,
  email,
  subscriptionValue,
  subscriptionEndDate,
) {
  if (auth0Id) {
    await common.runQuery(
      pgPool,
      `
      UPDATE ${usersTableName}
      SET ${usersTableCols.subscription} = $1,
          ${usersTableCols.subscriptionEndData} = $2
      WHERE ${usersTableCols.auth0_id} = $3
      `,
      [subscriptionValue, subscriptionEndDate, auth0Id],
    );
    return;
  }

  if (email) {
    await common.runQuery(
      pgPool,
      `
      UPDATE ${usersTableName}
      SET ${usersTableCols.subscription} = $1,
          ${usersTableCols.subscriptionEndData} = $2
      WHERE LOWER(${usersTableCols.email}) = LOWER($3)
      `,
      [subscriptionValue, subscriptionEndDate, email],
    );
  }
}

async function lookupAuth0IdBySubscription(pgPool, subscriptionId) {
  if (!subscriptionId) return null;
  const rows = await common.runQuery(
    pgPool,
    `
    SELECT auth0_id
    FROM stripe_subscriptions
    WHERE stripe_subscription_id = $1
    LIMIT 1
    `,
    [subscriptionId],
  );
  return rows.length ? rows[0].auth0_id : null;
}

async function resolveAuth0IdFromInvoice(pgPool, invoice) {
  const metadataAuth0 =
    invoice?.subscription_details?.metadata?.auth0_id ||
    invoice?.metadata?.auth0_id;
  if (metadataAuth0) return metadataAuth0;
  return lookupAuth0IdBySubscription(pgPool, invoice?.subscription);
}

async function resolveAuth0IdFromSubscription(pgPool, subscription) {
  const metadataAuth0 = subscription?.metadata?.auth0_id;
  if (metadataAuth0) return metadataAuth0;
  return lookupAuth0IdBySubscription(pgPool, subscription?.id);
}

function verifyStripeSignature(rawBody, signatureHeader, webhookSecret) {
  if (!signatureHeader) return false;

  const elements = signatureHeader.split(",");
  const timestamp = elements.find((e) => e.startsWith("t="))?.split("=")[1];
  const signatures = elements
    .filter((e) => e.startsWith("v1="))
    .map((e) => e.split("=")[1]);

  if (!timestamp || signatures.length === 0) return false;

  const signedPayload = `${timestamp}.${rawBody}`;
  const expected = crypto
    .createHmac("sha256", webhookSecret)
    .update(signedPayload, "utf8")
    .digest("hex");

  return signatures.some((sig) =>
    crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expected)),
  );
}

async function createCheckoutSession(
  reqBody,
  sessionToken,
  sessionSecret,
  pgPool,
  usersTableName,
  usersTableCols,
  stripeConfig,
  reqID,
) {
  const plan = reqBody?.plan;
  const planName = reqBody?.planName || "Growth";
  if (!["monthly", "annual"].includes(plan)) {
    return {
      status: 400,
      body: {
        success: false,
        body: {
          errorCode: "ERR_INVALID_PLAN",
          error: "Invalid plan selection",
          requestID: reqID,
        },
      },
    };
  }

  if (!stripeConfig?.secretKey) {
    return common.handleError("internal", "STRIPE_SECRET_MISSING", reqID);
  }

  const user = await getAuthenticatedUser(
    sessionToken,
    sessionSecret,
    pgPool,
    usersTableName,
    usersTableCols,
  );

  if (!user) {
    return common.handleError("auth", "NOT_AUTHENTICATED", reqID);
  }

  const priceId = stripeConfig?.prices?.[plan];
  if (!priceId) {
    return common.handleError("internal", "STRIPE_PRICE_MISSING", reqID);
  }

  await ensureStripeTables(pgPool);

  const successUrl = appendSessionId(stripeConfig.successUrl);
  const cancelUrl = stripeConfig.cancelUrl;

  try {
    const session = await stripeRequest(stripeConfig.secretKey, "checkout/sessions", {
      mode: "subscription",
      success_url: successUrl,
      cancel_url: cancelUrl,
      customer_email: user[usersTableCols.email],
      client_reference_id: user[usersTableCols.auth0_id],
      line_items: [{ price: priceId, quantity: 1 }],
      metadata: {
        auth0_id: user[usersTableCols.auth0_id],
        email: user[usersTableCols.email],
        plan,
        plan_name: planName,
        price_id: priceId,
      },
      subscription_data: {
        metadata: {
          auth0_id: user[usersTableCols.auth0_id],
          email: user[usersTableCols.email],
          plan,
          plan_name: planName,
          price_id: priceId,
        },
      },
    });

    const estimatedEndDate = calculateEndDateFromPlan(plan);
    await upsertStripeSubscription(
      pgPool,
      "stripe_checkout_session_id",
      session.id,
      {
        auth0_id: user[usersTableCols.auth0_id],
        email: user[usersTableCols.email],
        status: "pending",
        price_id: priceId,
        plan_interval: plan,
        plan_name: planName,
        subscription_start_date: new Date(),
        current_period_end: estimatedEndDate,
      },
    );

    return {
      status: 200,
      body: {
        success: true,
        body: { url: session.url },
      },
    };
  } catch (err) {
    return common.handleError("internal", err, reqID);
  }
}

async function getSubscriptionStatus(
  sessionToken,
  sessionSecret,
  pgPool,
  usersTableName,
  usersTableCols,
  reqID,
) {
  const user = await getAuthenticatedUser(
    sessionToken,
    sessionSecret,
    pgPool,
    usersTableName,
    usersTableCols,
  );

  if (!user) {
    return common.handleError("auth", "NOT_AUTHENTICATED", reqID);
  }

  await ensureStripeTables(pgPool);

  const rows = await common.runQuery(
    pgPool,
    `
    SELECT *
    FROM stripe_subscriptions
    WHERE auth0_id = $1
    ORDER BY updated_at DESC
    LIMIT 1
    `,
    [user[usersTableCols.auth0_id]],
  );

  let subscriptionRow = rows.length ? rows[0] : null;

  if (!subscriptionRow) {
    const emailRows = await common.runQuery(
      pgPool,
      `
      SELECT *
      FROM stripe_subscriptions
      WHERE LOWER(email) = LOWER($1)
      ORDER BY updated_at DESC
      LIMIT 1
      `,
      [user[usersTableCols.email]],
    );
    subscriptionRow = emailRows.length ? emailRows[0] : null;
  }

  if (!subscriptionRow) {
    return {
      status: 200,
      body: {
        success: true,
        body: {
          subscribed: false,
          status: null,
          plan_interval: null,
          plan_name: null,
          price_id: null,
          subscription_start_date: null,
          current_period_end: null,
        },
      },
    };
  }

  const subscription = subscriptionRow;
  const status = (subscription.status || "").toLowerCase();
  const endDate = subscription.current_period_end
    ? new Date(subscription.current_period_end)
    : null;
  const subscribed =
    ["active", "trialing", "checkout_completed"].includes(status) ||
    (endDate && !Number.isNaN(endDate.getTime())
      ? endDate.getTime() >= new Date().getTime()
      : false);
  const planName =
    subscription.plan_name || (subscribed ? "Growth" : null);

  return {
    status: 200,
    body: {
      success: true,
      body: {
        subscribed,
        status: subscription.status,
        plan_interval: subscription.plan_interval,
        plan_name: planName,
        price_id: subscription.price_id,
        subscription_start_date: subscription.subscription_start_date,
        current_period_end: subscription.current_period_end,
      },
    },
  };
}

async function handleStripeWebhook(
  rawBody,
  signatureHeader,
  stripeConfig,
  pgPool,
  usersTableName,
  usersTableCols,
  reqID,
) {
  if (!stripeConfig?.webhookSecret) {
    return common.handleError("internal", "STRIPE_WEBHOOK_SECRET_MISSING", reqID);
  }

  const rawText = rawBody?.toString("utf8") || "";
  const isValid = verifyStripeSignature(
    rawText,
    signatureHeader,
    stripeConfig.webhookSecret,
  );

  if (!isValid) {
    return {
      status: 400,
      body: { success: false, body: { errorCode: "ERR_STRIPE_SIGNATURE", error: "Invalid signature" } },
    };
  }

  let event;
  try {
    event = JSON.parse(rawText);
  } catch (err) {
    return common.handleError("internal", err, reqID);
  }

  await ensureStripeTables(pgPool);

  try {
    switch (event.type) {
      case "checkout.session.completed": {
        const session = event.data.object;
        const planInterval = normalizePlanInterval(session.metadata?.plan);
        const auth0Id =
          session.client_reference_id || session.metadata?.auth0_id || null;
        const email =
          session.customer_details?.email || session.metadata?.email || null;
        const estimatedEndDate = calculateEndDateFromPlan(planInterval);
        const planName = session.metadata?.plan_name || "Growth";
        await upsertStripeSubscription(
          pgPool,
          "stripe_checkout_session_id",
          session.id,
          {
            auth0_id: session.client_reference_id || session.metadata?.auth0_id,
            email: session.customer_details?.email || session.metadata?.email,
            stripe_customer_id: session.customer,
            stripe_subscription_id: session.subscription,
            status: "checkout_completed",
            price_id: session.metadata?.price_id,
            plan_interval: session.metadata?.plan,
            plan_name: planName,
            subscription_start_date: new Date(),
            current_period_end: estimatedEndDate,
          },
        );

        await updateUserSubscription(
          pgPool,
          usersTableName,
          usersTableCols,
          auth0Id,
          email,
          planInterval || "active",
          estimatedEndDate,
        );
        break;
      }
      case "invoice.paid": {
        const invoice = event.data.object;
        const lineItem = invoice.lines?.data?.[0];
        const periodEnd = lineItem?.period?.end
          ? new Date(lineItem.period.end * 1000)
          : undefined;
        const periodStart = lineItem?.period?.start
          ? new Date(lineItem.period.start * 1000)
          : undefined;
        const planInterval = normalizePlanInterval(
          lineItem?.price?.recurring?.interval,
        );
        const auth0Id = await resolveAuth0IdFromInvoice(pgPool, invoice);
        const email =
          invoice.customer_email ||
          invoice.customer_details?.email ||
          invoice?.metadata?.email ||
          null;
        const planName =
          invoice?.metadata?.plan_name ||
          invoice?.subscription_details?.metadata?.plan_name ||
          "Growth";

        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          invoice.subscription,
          {
            stripe_customer_id: invoice.customer,
            status: "active",
            price_id: lineItem?.price?.id,
            plan_interval: planInterval,
            plan_name: planName,
            subscription_start_date: periodStart || new Date(),
            current_period_end:
              periodEnd || calculateEndDateFromPlan(planInterval),
          },
        );

        const finalEndDate =
          periodEnd || calculateEndDateFromPlan(planInterval);

        await updateUserSubscription(
          pgPool,
          usersTableName,
          usersTableCols,
          auth0Id,
          email,
          planInterval || "active",
          finalEndDate,
        );
        break;
      }
      case "invoice.payment_failed": {
        const invoice = event.data.object;
        const auth0Id = await resolveAuth0IdFromInvoice(pgPool, invoice);
        const email =
          invoice.customer_email ||
          invoice.customer_details?.email ||
          invoice?.metadata?.email ||
          null;
        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          invoice.subscription,
          {
            stripe_customer_id: invoice.customer,
            status: "payment_failed",
          },
        );

        await updateUserSubscription(
          pgPool,
          usersTableName,
          usersTableCols,
          auth0Id,
          email,
          null,
          null,
        );
        break;
      }
      case "customer.subscription.updated": {
        const subscription = event.data.object;
        const priceId = subscription.items?.data?.[0]?.price?.id;
        const periodEnd = subscription.current_period_end
          ? new Date(subscription.current_period_end * 1000)
          : undefined;
        const periodStart = subscription.current_period_start
          ? new Date(subscription.current_period_start * 1000)
          : undefined;
        const planInterval = normalizePlanInterval(
          subscription.items?.data?.[0]?.price?.recurring?.interval,
        );
        const auth0Id = await resolveAuth0IdFromSubscription(pgPool, subscription);
        const email = subscription.metadata?.email || null;
        const planName = subscription.metadata?.plan_name || "Growth";
        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          subscription.id,
          {
            stripe_customer_id: subscription.customer,
            status: subscription.status,
            price_id: priceId,
            plan_interval: planInterval,
            plan_name: planName,
            subscription_start_date: periodStart || new Date(),
            current_period_end:
              periodEnd || calculateEndDateFromPlan(planInterval),
          },
        );

        if (ACTIVE_SUBSCRIPTION_STATUSES.has(subscription.status)) {
          const finalEndDate =
            periodEnd || calculateEndDateFromPlan(planInterval);
          await updateUserSubscription(
            pgPool,
            usersTableName,
            usersTableCols,
            auth0Id,
            email,
            planInterval || "active",
            finalEndDate,
          );
        } else if (
          ["canceled", "unpaid", "incomplete_expired"].includes(
            subscription.status,
          )
        ) {
          await updateUserSubscription(
            pgPool,
            usersTableName,
            usersTableCols,
            auth0Id,
            email,
            null,
            null,
          );
        }
        break;
      }
      default:
        break;
    }
  } catch (err) {
    return common.handleError("internal", err, reqID);
  }

  return { status: 200, body: { success: true, body: { received: true } } };
}

module.exports = {
  createCheckoutSession,
  getSubscriptionStatus,
  handleStripeWebhook,
};
