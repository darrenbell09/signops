/* Phase 6 setup wizard — same-origin only (CSP script-src 'self'). */
(function () {
  function csrfHeaders() {
    return { "Content-Type": "application/json", "Accept": "application/json" };
  }
  function showError(el, message) {
    if (!el) return;
    el.textContent = message || "";
    el.hidden = !message;
  }
  var urlForm = document.getElementById("setupUrlForm");
  if (urlForm) {
    urlForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var err = document.getElementById("setupUrlError");
      var url = (document.getElementById("publicBaseUrl") || {}).value || "";
      fetch("/api/setup/url", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: JSON.stringify({ public_base_url: url, allowed_hosts: "" })
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not save the address.");
            return;
          }
          window.location.reload();
        });
      }).catch(function () { showError(err, "Could not save the address."); });
    });
  }
  var providerSelect = document.getElementById("idpProvider");
  function syncProviderFields() {
    var p = providerSelect ? providerSelect.value : "entra";
    document.querySelectorAll("[data-provider-fields]").forEach(function (node) {
      node.hidden = node.getAttribute("data-provider-fields") !== p;
    });
  }
  if (providerSelect) {
    providerSelect.addEventListener("change", syncProviderFields);
    syncProviderFields();
  }
  var signinForm = document.getElementById("setupSigninForm");
  if (signinForm) {
    signinForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var err = document.getElementById("setupSigninError");
      var provider = (document.getElementById("idpProvider") || {}).value || "entra";
      var payload = {
        provider: provider,
        entra_tenant_id: (document.getElementById("entraTenantId") || {}).value || "",
        entra_client_id: (document.getElementById("entraClientId") || {}).value || "",
        entra_client_secret: (document.getElementById("entraClientSecret") || {}).value || "",
        google_client_id: (document.getElementById("googleClientId") || {}).value || "",
        google_client_secret: (document.getElementById("googleClientSecret") || {}).value || "",
        google_hosted_domains: (document.getElementById("googleHostedDomains") || {}).value || "",
        admin_emails: (document.getElementById("adminEmails") || {}).value || ""
      };
      fetch("/api/setup/signin", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: JSON.stringify(payload)
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not save sign-in settings.");
            return;
          }
          window.location.reload();
        });
      }).catch(function () { showError(err, "Could not save sign-in settings."); });
    });
  }
  var finishBtn = document.getElementById("setupFinish");
  if (finishBtn) {
    finishBtn.addEventListener("click", function () {
      var err = document.getElementById("setupFinishError");
      fetch("/api/setup/finish", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: "{}"
      }).then(function (res) {
        return res.json().then(function (body) {
          if (!res.ok) {
            showError(err, (body && body.detail && body.detail.message) || "Could not finish setup.");
            return;
          }
          window.location.href = "/login";
        });
      }).catch(function () { showError(err, "Could not finish setup."); });
    });
  }
})();
