const express = require("express");
const common = require("../common/common.js");
const app = common.createApp();

// Import page renders
const { renderHomePage } = require("./home");
const { renderAuthPage } = require("./auth");

app.get("/", (req, res) => {
  const html = renderHomePage();
  res.send(html);
});

app.get("/auth", (req, res) => {
  const html = renderAuthPage(req.query.signup);
  res.send(html);
});

app.listen(3000, () => {
  console.log("Webpage Backend Renderers running in port 3000");
});
