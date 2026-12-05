/* Shared page effects: scroll reveal, count-up numbers, card tilt + light, cursor dot,
   and in-app navigation links. Safe to run many times (Streamlit re-renders pages). */
(function () {
  const W = window;
  const reduce = W.matchMedia && W.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // --- scroll reveal -------------------------------------------------------------
  const io = W.__acmeIO || (W.__acmeIO = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (e.isIntersecting) { e.target.classList.add("in"); W.__acmeIO.unobserve(e.target); }
    }
  }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" }));
  document.querySelectorAll(".reveal:not(.in)").forEach((el) => reduce ? el.classList.add("in") : io.observe(el));

  // --- count-up numbers: <span data-count="367" data-suffix="+"> ------------------
  const counter = W.__acmeCount || (W.__acmeCount = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const el = e.target, end = parseFloat(el.dataset.count), dec = (el.dataset.count.split(".")[1] || "").length;
      const suffix = el.dataset.suffix || "", start = performance.now(), dur = 1400;
      W.__acmeCount.unobserve(el);
      const tick = (now) => {
        const k = Math.min(1, (now - start) / dur), v = end * (1 - Math.pow(1 - k, 3));
        el.textContent = v.toFixed(dec) + suffix;
        if (k < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    }
  }, { threshold: 0.5 }));
  document.querySelectorAll("[data-count]:not([data-counted])").forEach((el) => {
    el.dataset.counted = "1";
    if (reduce) { el.textContent = el.dataset.count + (el.dataset.suffix || ""); } else { counter.observe(el); }
  });

  // --- card tilt + light that follows the mouse ------------------------------------
  document.querySelectorAll(".acme-card:not([data-fx])").forEach((card) => {
    card.dataset.fx = "1";
    if (reduce) return;
    card.addEventListener("mousemove", (ev) => {
      const r = card.getBoundingClientRect(), x = (ev.clientX - r.left) / r.width, y = (ev.clientY - r.top) / r.height;
      card.style.setProperty("--mx", (x * 100) + "%");
      card.style.setProperty("--my", (y * 100) + "%");
      card.style.setProperty("--ry", ((x - 0.5) * 6) + "deg");
      card.style.setProperty("--rx", ((0.5 - y) * 6) + "deg");
    });
    card.addEventListener("mouseleave", () => { card.style.setProperty("--rx", "0deg"); card.style.setProperty("--ry", "0deg"); });
  });

  // --- cursor dot (created once per browser tab) -----------------------------------
  if (!W.__acmeCursor && !reduce && W.matchMedia("(pointer: fine)").matches) {
    const dot = document.createElement("div");
    dot.id = "acme-cursor";
    document.body.appendChild(dot);
    let x = -100, y = -100, tx = -100, ty = -100;
    W.addEventListener("mousemove", (e) => { tx = e.clientX; ty = e.clientY; dot.classList.add("on");
      dot.classList.toggle("big", !!e.target.closest("a, button, .acme-card, .acme-node, [data-nav]")); }, { passive: true });
    document.addEventListener("mouseleave", () => dot.classList.remove("on"));
    const loop = () => { x += (tx - x) * 0.22; y += (ty - y) * 0.22; dot.style.transform = `translate(${x}px, ${y}px) translate(-50%, -50%)`; requestAnimationFrame(loop); };
    loop();
    W.__acmeCursor = dot;
  }

  // --- in-app navigation: <a data-nav="crisis-manager"> clicks the matching top-nav link
  document.querySelectorAll("[data-nav]:not([data-navfx])").forEach((a) => {
    a.dataset.navfx = "1";
    a.addEventListener("click", (ev) => {
      const target = a.dataset.nav;
      const link = [...document.querySelectorAll("header a[href]")].find((l) => {
        const p = new URL(l.href, location.href).pathname.replace(/\/+$/, "");
        return target === "" ? p === "" || p === "/" : p.endsWith("/" + target);
      });
      if (link) { ev.preventDefault(); link.click(); W.scrollTo({ top: 0 }); }
    });
  });
})();
