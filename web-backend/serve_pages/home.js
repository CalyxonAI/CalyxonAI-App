const express = require("express");
const fs = require("fs");
const path = require("path");

const app = express();

const mainHomePage = "/home/webmain/htdocs/calyxonai.com/index copy.html";
const homePageComponents = "/home/webmain/htdocs/calyxonai.com/Home";

function renderPage() {
  let html = fs.readFileSync(mainHomePage, "utf8");

  html = html.replace(
    "[[style]]",
    fs.readFileSync(path.join(homePageComponents, "style.css"), "utf8")
  );
  html = html.replace(
    "[[navbar]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/navbar.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[hero_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/hero.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[features_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/features.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[how_it_works_section]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/how-it-works.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[sample_opportunities_sections]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/sample-opportunities.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[footer]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/footer.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[signup-modal]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/signup-modal.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[t&c-modal]]",
    fs.readFileSync(
      path.join(homePageComponents, "Components/t&c-modal.html"),
      "utf8"
    )
  );
  html = html.replace(
    "[[script]]",
    fs.readFileSync(path.join(homePageComponents, "script.js"), "utf8")
  );
  //   const pagePath = path.join(FRONTEND_ROOT, "pages", `${pageName}.html`);
  //   let html = fs.readFileSync(pagePath, "utf8");

  //   // Inject partials
  //   html = html.replace(
  //     "{{navbar}}",
  //     fs.readFileSync(path.join(FRONTEND_ROOT, "partials/navbar.html"), "utf8")
  //   );

  //   html = html.replace(
  //     "{{footer}}",
  //     fs.readFileSync(path.join(FRONTEND_ROOT, "partials/footer.html"), "utf8")
  //   );

  //   // Meta replacements (SEO)
  //   for (const key in replacements) {
  //     html = html.replaceAll(`{{${key}}}`, replacements[key]);
  //   }

  return html;
}

app.get("/", (req, res) => {
  const html = renderPage();
  res.send(html);
});

app.listen(3000, () => {
  console.log("Home Page backend renderer running in port 3000");
});
