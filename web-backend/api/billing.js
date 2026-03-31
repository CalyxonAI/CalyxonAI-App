const crypto = require("crypto");
const jwt = require("jsonwebtoken");
const common = require("../common/common.js");

const STRIPE_API_VERSION = "2026-02-25.clover";

let stripeTablesReady = false;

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
      current_period_end TIMESTAMPTZ,
      created_at TIMESTAMPTZ DEFAULT NOW(),
      updated_at TIMESTAMPTZ DEFAULT NOW()
    )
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
        price_id: priceId,
      },
      subscription_data: {
        metadata: {
          auth0_id: user[usersTableCols.auth0_id],
          email: user[usersTableCols.email],
          plan,
          price_id: priceId,
        },
      },
    });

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

  if (!rows.length) {
    return {
      status: 200,
      body: {
        success: true,
        body: {
          subscribed: false,
          status: null,
          plan_interval: null,
          price_id: null,
          current_period_end: null,
        },
      },
    };
  }

  const subscription = rows[0];
  const status = (subscription.status || "").toLowerCase();
  const subscribed = ["active", "trialing", "checkout_completed"].includes(
    status,
  );

  return {
    status: 200,
    body: {
      success: true,
      body: {
        subscribed,
        status: subscription.status,
        plan_interval: subscription.plan_interval,
        price_id: subscription.price_id,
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
          },
        );
        break;
      }
      case "invoice.paid": {
        const invoice = event.data.object;
        const lineItem = invoice.lines?.data?.[0];
        const periodEnd = lineItem?.period?.end
          ? new Date(lineItem.period.end * 1000)
          : undefined;
        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          invoice.subscription,
          {
            stripe_customer_id: invoice.customer,
            status: "active",
            price_id: lineItem?.price?.id,
            current_period_end: periodEnd,
          },
        );
        break;
      }
      case "invoice.payment_failed": {
        const invoice = event.data.object;
        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          invoice.subscription,
          {
            stripe_customer_id: invoice.customer,
            status: "payment_failed",
          },
        );
        break;
      }
      case "customer.subscription.updated": {
        const subscription = event.data.object;
        const priceId = subscription.items?.data?.[0]?.price?.id;
        const periodEnd = subscription.current_period_end
          ? new Date(subscription.current_period_end * 1000)
          : undefined;
        await upsertStripeSubscription(
          pgPool,
          "stripe_subscription_id",
          subscription.id,
          {
            stripe_customer_id: subscription.customer,
            status: subscription.status,
            price_id: priceId,
            current_period_end: periodEnd,
          },
        );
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
