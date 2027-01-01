/* Login / setup page behaviour: redirecting state, pageshow restore, no auto-provider redirect. */
(function () {
  function ready(fn) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
    else fn();
  }

  ready(function () {
    var heading = document.getElementById("loginHeading") || document.getElementById("loginNotice");
    if (heading && typeof heading.focus === "function") {
      try { heading.focus({ preventScroll: true }); } catch (e) { heading.focus(); }
    }

    var buttons = Array.prototype.slice.call(document.querySelectorAll("a.idp-btn[data-provider]"));
    var status = document.getElementById("loginStatus");
    var busy = false;

    function setBusy(selected) {
      busy = true;
      buttons.forEach(function (btn) {
        if (btn === selected) {
          btn.setAttribute("aria-busy", "true");
          if (!btn.querySelector(".spin")) {
            var spin = document.createElement("span");
            spin.className = "spin";
            spin.setAttribute("aria-hidden", "true");
            btn.appendChild(spin);
          }
          var provider = btn.getAttribute("data-provider");
          var label = provider === "google" ? "Opening Google…" : "Opening Microsoft…";
          if (status) status.textContent = label;
        } else {
          btn.setAttribute("aria-disabled", "true");
        }
      });
    }

    buttons.forEach(function (btn) {
      btn.addEventListener("click", function (ev) {
        if (busy) {
          ev.preventDefault();
          return;
        }
        setBusy(btn);
      });
    });

    window.addEventListener("pageshow", function () {
      busy = false;
      buttons.forEach(function (btn) {
        btn.removeAttribute("aria-disabled");
        btn.removeAttribute("aria-busy");
        var spin = btn.querySelector(".spin");
        if (spin) spin.remove();
      });
      if (status) status.textContent = "";
    });
  });
})();
