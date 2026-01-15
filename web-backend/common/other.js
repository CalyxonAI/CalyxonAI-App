const express = require("express");
const crypto = require("crypto");
const cors = require("cors");
const cookieParser = require("cookie-parser");
const errorHandling = require("./errorHandling");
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

  app.use(cors());
  app.use(requestIdMiddleware); // Attach Request ID to every request
  app.use(express.json());
  app.use(cookieParser());
  app.use((req, res, next) => {
    const ip =
      req.ip ||
      req.headers["x-forwarded-for"]?.split(",")[0] ||
      req.socket.remoteAddress;
    req.ip = ip;

    next();
  }); // Run needed code for every request

  return app;
}

function loadConf() {
  const conf = require("../../conf.json");
  console.log(JSON.stringify(conf, null, 2));
  console.log(JSON.stringify(process.env, null, 2));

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
      const envVal = process.env[envVarName];
      return envVal ? envVal.trim() : null;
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
      return errorHandling.handleError("validation", "INVALID_EMAIL");
    }
  }
  if (type === "accountexists") {
    if (!value || value === 0) {
      return errorHandling.handleError("auth", "ACCOUNT_NOT_FOUND");
    }
  }
  if (type === "accountnotexists") {
    if (value && value > 0) {
      return errorHandling.handleError("auth", "ACCOUNT_ALREADY_EXISTS");
    }
  }
  if (type === "session") {
    if (!value) {
      return errorHandling.handleError("auth", "NOT_AUTHENTICATED");
    }
  }

  return null;
}

module.exports = {
  createApp,
  loadConf,
  apiFunc,
  validateValue,
};
