const fs = require("fs");
const path = require("path");
const conf = require("../../conf.json");

const mainTermsPage = conf["paths"]["Frontend"]["termsPage"];
const mainPrivacyPage = conf["paths"]["Frontend"]["privacyPage"];
const mainCookiesPage = conf["paths"]["Frontend"]["cookiesPage"];

const htmlReplace = {};

function renderTermsPage() {
  let html = fs.readFileSync(mainTermsPage, "utf8");

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

function renderPrivacyPage() {
  let html = fs.readFileSync(mainPrivacyPage, "utf8");

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

function renderCookiesPage() {
  let html = fs.readFileSync(mainCookiesPage, "utf8");

  Object.entries(htmlReplace).forEach(([key, value]) => {
    html = html.replace(`[[${key}]]`, value);
  });

  return html;
}

module.exports = {
  renderTermsPage,
  renderCookiesPage,
  renderPrivacyPage,
};
