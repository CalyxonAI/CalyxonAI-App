const express = require("express");
const common = require("../common/common.js");
const conf = require("../../conf.json");
const app = common.createApp();

// Import page renders
const { renderHomePage } = require("./home");
const { renderPricingPage } = require("./pricing");
const { renderDashboardPage } = require("./dashboard");
const {
  renderTermsPage,
  renderPrivacyPage,
  renderCookiesPage,
} = require("./legal");

app.get("/", (req, res) => {
  const html = renderHomePage();
  res.send(html);
});

app.get("/dashboard", (req, res) => {
  const html = renderDashboardPage(req.query.signup);
  res.send(html);
});

app.get("/pricing", (req, res) => {
  const html = renderPricingPage();
  res.send(html);
});

app.get("/terms", (req, res) => {
  const html = renderTermsPage();
  res.send(html);
});

app.get("/privacy", (req, res) => {
  const html = renderPrivacyPage();
  res.send(html);
});

app.get("/cookies", (req, res) => {
  const html = renderCookiesPage();
  res.send(html);
});

app.listen(conf.ports.servePages, () => {
  console.log("Webpage Backend Renderers running in port 3000");
});
