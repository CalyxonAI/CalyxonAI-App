const express = require("express");
const common = require("../common/common.js");
const conf = require("../../conf.json");
const app = common.createApp();

// Import page renders
const { renderHomePage } = require("./home");
const { renderAuthPage } = require("./auth");
const { renderDashboardPage } = require("./dashboard");

app.get("/", (req, res) => {
  const html = renderHomePage();
  res.send(html);
});

app.get("/auth", (req, res) => {
  const html = renderAuthPage(req.query.signup);
  res.send(html);
});

app.get("/dashboard", (req, res) => {
  const html = renderDashboardPage(req.query.signup);
  res.send(html);
});

app.listen(conf.ports.servePages, () => {
  console.log("Webpage Backend Renderers running in port 3000");
});
