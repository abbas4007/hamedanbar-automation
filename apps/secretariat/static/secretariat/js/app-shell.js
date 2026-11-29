(function () {
    "use strict";

    var root = document.documentElement;
    var themeKey = "hmdbareblagh-theme";
    var themeColorMeta = document.getElementById("appThemeColor");

    function readTheme() {
        try {
            return localStorage.getItem(themeKey) === "dark" ? "dark" : "light";
        } catch (_) {
            return root.dataset.theme === "dark" ? "dark" : "light";
        }
    }

    function updateThemeControls(theme) {
        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            var isDark = theme === "dark";
            var label = button.querySelector("[data-theme-label]");
            button.setAttribute("aria-pressed", isDark ? "true" : "false");
            button.setAttribute("aria-label", isDark ? "تغییر به حالت روشن" : "تغییر به حالت تاریک");
            button.setAttribute("title", isDark ? "تغییر به حالت روشن" : "تغییر به حالت تاریک");
            if (label) label.textContent = isDark ? "حالت روشن" : "حالت تیره";
        });
        if (themeColorMeta) {
            themeColorMeta.setAttribute("content", theme === "dark" ? "#0b1422" : "#f5f6f8");
        }
    }

    function applyTheme(theme, persist) {
        theme = theme === "dark" ? "dark" : "light";
        root.dataset.theme = theme;
        root.style.colorScheme = theme;
        updateThemeControls(theme);
        if (persist) {
            try { localStorage.setItem(themeKey, theme); } catch (_) { /* Private browsing may block storage. */ }
        }
    }

    applyTheme(readTheme(), false);

    document.addEventListener("click", function (event) {
        var themeButton = event.target.closest("[data-theme-toggle]");
        if (themeButton) {
            applyTheme(root.dataset.theme === "dark" ? "light" : "dark", true);
            return;
        }

        var menuButton = event.target.closest("#sidebarToggle");
        var sidebar = document.getElementById("appSidebar");
        var backdrop = document.getElementById("sidebarBackdrop");
        if (!sidebar || !backdrop) return;

        if (menuButton) {
            var opened = document.body.classList.toggle("sidebar-open");
            menuButton.setAttribute("aria-expanded", opened ? "true" : "false");
        } else if (event.target === backdrop || event.target.closest("#appSidebar a")) {
            closeSidebar();
        }
    });

    function closeSidebar() {
        document.body.classList.remove("sidebar-open");
        var toggle = document.getElementById("sidebarToggle");
        if (toggle) toggle.setAttribute("aria-expanded", "false");
    }

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") closeSidebar();
    });

    window.addEventListener("resize", function () {
        if (window.innerWidth > 991) closeSidebar();
    }, { passive: true });
})();
