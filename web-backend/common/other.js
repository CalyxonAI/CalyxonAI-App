const express = require("express");
const crypto = require("crypto");
const cors = require("cors");
const cookieParser = require("cookie-parser");
const common = require("./common");
require("dotenv").config();

function generateRequestId() {
  const ts =
    new Date()
      .toISOString() // 2025-12-16T10:45:33.123Z
      .replace(/[-:.]/g, "") // 20251216T104533123Z
      .slice(0, 15) + "Z"; // 20251216T104533Z

  const rand = crypto.randomBytes(3).toString("hex"); // 6 chars

  return `req_${ts}_${rand}`;
}

function requestIdMiddleware(req, res, next) {
  const incomingId = req.headers["x-request-id"];
  req.requestId = incomingId || generateRequestId();
  res.setHeader("X-Request-ID", req.requestId);
  next();
}

function createApp() {
  const app = express();

  const allowedOrigins = [
    "https://calyxonai.com",
    "https://www.convertsimple.com",
  ];

  app.use(
    cors({
      origin: function (origin, callback) {
        if (!origin) return callback(null, true); // server-to-server
        if (allowedOrigins.includes(origin)) {
          return callback(null, true);
        }
        callback(new Error("Not allowed by CORS"));
      },
      credentials: true,
    })
  );
  app.use(requestIdMiddleware); // Attach Request ID to every request
  app.use(express.json());
  app.use(cookieParser());

  return app;
}

function loadConf() {
  const conf = require("../../conf.json");
  // console.log(conf);
  function walkAndClone(value, transformFn) {
    if (Array.isArray(value)) {
      return value.map((item) => walkAndClone(item, transformFn));
    }

    if (value !== null && typeof value === "object") {
      return Object.fromEntries(
        Object.entries(value).map(([k, v]) => [k, walkAndClone(v, transformFn)])
      );
    }

    return transformFn(value);
  }
  return walkAndClone(conf, (val) => {
    if (typeof val === "string" && val.startsWith(".env/")) {
      const envVarName = val.slice(5);
      return process.env[envVarName] ?? null;
    }
    return val;
  });
}

async function apiFunc(func, res, args) {
  const response = await func(...args);
  if (response.cookies && Array.isArray(response.cookies)) {
    response.cookies.forEach((cookie) => {
      res.cookie(cookie.name, cookie.value, cookie.options);
    });
  }
  res.status(response.status).json(response.body);
}

function validateValue(type, value) {
  if (type === "email") {
    if (!value || typeof value !== "string" || !value.includes("@")) {
      return handleError("INVALID_EMAIL");
    }
  }
  if (type === "accountexists") {
    if (!value || value === 0) {
      return handleError("ACCOUNT_NOT_FOUND");
    }
  }
  if (type === "accountnotexists") {
    if (value && value > 0) {
      return handleError("ACCOUNT_ALREADY_EXISTS");
    }
  }

  return true;
}

module.exports = {
  createApp,
  loadConf,
  apiFunc,
  validateValue,
};
