(() => {
  "use strict";
  const machAxis = [0.2, 0.5, 1, 2, 3, 4.5];
  const aoaAxis = [-5, 0, 5, 10];
  const tables = {
    CA: [
      [0.286, 0.278, 0.291, 0.325],
      [0.301, 0.294, 0.31, 0.351],
      [0.421, 0.409, 0.435, 0.492],
      [0.348, 0.337, 0.361, 0.419],
      [0.316, 0.307, 0.332, 0.388],
      [0.289, 0.281, 0.306, 0.363],
    ],
    CN: [
      [-0.12, 0.02, 0.16, 0.31],
      [-0.05, 0.15, 0.34, 0.53],
      [0.1, 0.34, 0.6, 0.87],
      [0.36, 0.6, 0.88, 1.17],
      [0.28, 0.5, 0.72, 0.95],
      [0.18, 0.32, 0.46, 0.63],
    ],
    CM: [
      [0.041, 0.01, -0.025, -0.064],
      [0.052, 0.012, -0.031, -0.079],
      [0.068, 0.016, -0.041, -0.101],
      [0.079, 0.019, -0.051, -0.122],
      [0.064, 0.015, -0.043, -0.105],
      [0.049, 0.011, -0.033, -0.083],
    ],
  };
  const state = {
    mach: 2.6,
    aoa: 4.2,
    beta: 0.3,
    edits: { CA: null, CN: null, CM: null },
    editKey: "CA",
    rawInvalid: false,
  };
  const $ = (id) => document.getElementById(id);
  const finite = Number.isFinite;
  const clamp = (n, min, max) =>
    Math.min(max, Math.max(min, finite(n) ? n : min));
  const coeff = (n) => (finite(n) ? n.toFixed(3).replace("-", "−") : "—");
  const angle = (n) => `${n < 0 ? "−" : ""}${Math.abs(n).toFixed(1)}°`;
  function bracket(axis, value) {
    if (!finite(value) || value < axis[0] || value > axis[axis.length - 1])
      return null;
    if (value === axis[axis.length - 1])
      return [axis.length - 2, axis.length - 1];
    for (let i = 0; i < axis.length - 1; i++)
      if (value >= axis[i] && value <= axis[i + 1]) return [i, i + 1];
    return null;
  }
  function interpolate(key) {
    const mi = bracket(machAxis, state.mach),
      ai = bracket(aoaAxis, state.aoa);
    if (!mi || !ai) return null;
    const v = tables[key],
      tm = (state.mach - machAxis[mi[0]]) / (machAxis[mi[1]] - machAxis[mi[0]]),
      ta = (state.aoa - aoaAxis[ai[0]]) / (aoaAxis[ai[1]] - aoaAxis[ai[0]]);
    const low = v[mi[0]][ai[0]] * (1 - ta) + v[mi[0]][ai[1]] * ta,
      high = v[mi[1]][ai[0]] * (1 - ta) + v[mi[1]][ai[1]] * ta;
    const value = low * (1 - tm) + high * tm;
    return finite(value) ? { value, mi, ai } : null;
  }
  function model() {
    const base = {
      CA: interpolate("CA"),
      CN: interpolate("CN"),
      CM: interpolate("CM"),
    };
    const values = {};
    Object.keys(tables).forEach((k) => {
      values[k] = base[k]
        ? state.rawInvalid && state.editKey === k
          ? null
          : (state.edits[k] ?? base[k].value)
        : null;
    });
    return { base, values };
  }
  function delta(value, base) {
    return finite(value) && finite(base) && Math.abs(base) > 1e-9
      ? ((value - base) / Math.abs(base)) * 100
      : null;
  }
  function status(m) {
    if (!m.base.CA || !m.base.CN || !m.base.CM)
      return {
        kind: "blocked",
        title: "OUTSIDE SOURCE RANGE",
        detail: "No interpolation · no extrapolation",
      };
    if (state.rawInvalid || !finite(m.values[state.editKey]))
      return {
        kind: "blocked",
        title: "INVALID SOURCE VALUE",
        detail: `${state.editKey} is not a finite number`,
      };
    if (m.values.CA <= 0)
      return {
        kind: "blocked",
        title: "INVALID SOURCE VALUE",
        detail: "CA must be positive for drag",
      };
    if (m.values.CM >= 0)
      return {
        kind: "warning",
        title: "REVIEW INPUT",
        detail: "CM restoring sign is reversed",
      };
    return {
      kind: "valid",
      title: "VALID FOR THIS POINT",
      detail: `Mach ${state.mach.toFixed(2)} · AoA ${angle(state.aoa)} · 4 cells interpolated`,
    };
  }
  function setLine(el, x1, y1, angleDeg, length) {
    const r = (angleDeg * Math.PI) / 180;
    el.setAttribute("x1", x1.toFixed(1));
    el.setAttribute("y1", y1.toFixed(1));
    el.setAttribute("x2", (x1 + Math.cos(r) * length).toFixed(1));
    el.setAttribute("y2", (y1 + Math.sin(r) * length).toFixed(1));
  }
  function setSvgHidden(el, shouldHide) {
    el.toggleAttribute("hidden", shouldHide);
  }
  function render(m) {
    const s = status(m),
      inside = !!m.base.CA,
      caInvalid = inside && finite(m.values.CA) && m.values.CA <= 0;
    const row = $("status-row");
    row.className = `status-row ${s.kind}`;
    $("status-mark").textContent =
      s.kind === "valid" ? "✓" : s.kind === "warning" ? "!" : "×";
    $("status-title").textContent = s.title;
    $("status-detail").textContent = s.detail;
    $("status-source").textContent = inside
      ? "Source: local sample"
      : "Source: outside sample";
    ["mach", "aoa", "beta"].forEach((k) => {
      const value = state[k],
        decimals = k === "mach" ? 2 : 1;
      $(`${k}-range`).value = value;
      $(`${k}-number`).value = value.toFixed(decimals);
      $(`${k}-output`).textContent =
        k === "mach" ? value.toFixed(2) : angle(value);
    });
    const bases = m.base,
      vals = m.values;
    ["CA", "CN", "CM"].forEach((k) => {
      $(k.toLowerCase() + "-value").textContent = coeff(
        inside &&
          !(
            (state.rawInvalid && state.editKey === k) ||
            (k === "CA" && vals.CA !== null && vals.CA <= 0)
          )
          ? vals[k]
          : null,
      );
      $("readout-" + k.toLowerCase()).textContent = coeff(
        inside &&
          !(state.rawInvalid && state.editKey === k) &&
          !(k === "CA" && vals.CA !== null && vals.CA <= 0)
          ? vals[k]
          : null,
      );
      const bar = $(k.toLowerCase() + "-bar");
      const v = vals[k];
      const ratio =
        finite(v) && finite(bases[k]?.value)
          ? clamp(Math.abs(v) / (Math.abs(bases[k].value) * 1.8), 0, 0.98)
          : 0;
      bar.style.width = `${ratio * 100}%`;
      $(`effect-arrow-${k.toLowerCase()}`).hidden =
        !inside ||
        (state.rawInvalid && state.editKey === k) ||
        (k === "CA" && finite(vals.CA) && vals.CA <= 0);
    });
    const editBase = bases[state.editKey]?.value ?? null,
      editValue = vals[state.editKey];
    $("edit-value").disabled = editBase === null;
    if (!state.rawInvalid)
      $("edit-value").value = finite(editValue) ? editValue.toFixed(3) : "";
    $("edit-value").setAttribute(
      "aria-invalid",
      String(
        state.rawInvalid ||
          (state.editKey === "CA" && finite(editValue) && editValue <= 0),
      ),
    );
    const d = delta(editValue, editBase);
    $("edit-message").hidden = !(
      state.rawInvalid ||
      (state.editKey === "CA" && finite(editValue) && editValue <= 0)
    );
    $("edit-message").textContent = state.rawInvalid
      ? "Enter a finite value. The selected response is withheld."
      : "CA must be greater than zero. Drag response is unavailable.";
    const drag = $("drag-vector"),
      normal = $("normal-vector"),
      moment = $("moment-vector");
    const wind = -state.aoa;
    $("wind-lines").setAttribute("transform", `rotate(${wind} 120 300)`);
    $("wind-label").setAttribute("transform", `rotate(${wind} 120 300)`);
    $("aoa-label").textContent = `α ${angle(state.aoa)}`;
    const a = (state.aoa * Math.PI) / 180;
    $("aoa-arc").setAttribute(
      "d",
      `M260 119 A42 42 0 0 ${state.aoa >= 0 ? 1 : 0} ${(260 + Math.sin(a) * 42).toFixed(1)} ${(119 - Math.cos(a) * 42).toFixed(1)}`,
    );
    if (!inside) {
      setSvgHidden(drag, true);
      setSvgHidden(normal, true);
      setSvgHidden(moment, true);
      setSvgHidden($("drag-label"), true);
      setSvgHidden($("normal-label"), true);
      setSvgHidden($("moment-label"), true);
      setSvgHidden($("unavailable"), false);
    } else {
      setSvgHidden($("unavailable"), true);
      const hideCA =
        (state.rawInvalid && state.editKey === "CA") ||
        (vals.CA !== null && vals.CA <= 0);
      const hideCN = state.rawInvalid && state.editKey === "CN";
      const hideCM = state.rawInvalid && state.editKey === "CM";
      setSvgHidden(drag, hideCA);
      setSvgHidden(normal, hideCN);
      setSvgHidden(moment, hideCM);
      setSvgHidden($("drag-label"), hideCA);
      setSvgHidden($("normal-label"), hideCN);
      setSvgHidden($("moment-label"), hideCM);
      if (!hideCA)
        setLine(
          drag,
          260,
          285,
          wind + 180,
          80 * clamp(vals.CA / (bases.CA.value || 1), 0.2, 2.2),
        );
      if (!hideCN)
        setLine(
          normal,
          260,
          285,
          wind - 90,
          80 *
            clamp(
              Math.abs(vals.CN) / (Math.abs(bases.CN.value) || 1),
              0.2,
              2.2,
            ),
        );
      if (!hideCM) {
        const r =
          44 +
          clamp(
            Math.abs(vals.CM) / (Math.abs(bases.CM.value) || 0.01),
            0.25,
            2,
          ) *
            5;
        moment.setAttribute(
          "d",
          vals.CM >= 0
            ? `M${260 + r} 380 A${r} ${r} 0 0 0 ${260 - r} 380`
            : `M${260 - r} 380 A${r} ${r} 0 0 1 ${260 + r} 380`,
        );
      }
    }
    const vehicleState = $("vehicle-state");
    vehicleState.className = `vehicle-state ${s.kind}`;
    if (!inside) {
      $("vehicle-state-title").textContent = "Response unavailable";
      $("vehicle-sentence").textContent =
        "No response shown — this point is outside the source table.";
    } else if (caInvalid) {
      $("vehicle-state-title").textContent = "Drag response unavailable";
      $("vehicle-sentence").textContent =
        "Drag response unavailable — enter a positive finite CA. Normal force and pitching moment remain visible.";
    } else if (state.rawInvalid && state.editKey) {
      $("vehicle-state-title").textContent =
        `${state.editKey} response unavailable`;
      $("vehicle-sentence").textContent =
        state.editKey === "CA"
          ? "Drag response unavailable — enter a positive finite CA."
          : "Selected response is withheld until the value is finite.";
    } else if (vals.CM >= 0) {
      $("vehicle-state-title").textContent = "Review pitching moment";
      $("vehicle-sentence").textContent =
        "CM is positive here; the restoring tendency is reversed.";
    } else {
      $("vehicle-state-title").textContent = "Stable at this point";
      $("vehicle-sentence").textContent =
        `At Mach ${state.mach.toFixed(2)} and α ${angle(state.aoa)}, normal force rises with α and the restoring moment remains negative.`;
    }
    $("vehicle-svg-desc").textContent = !inside
      ? "Silver vertical rocket. Aerodynamic response is withheld because the operating point is outside the local source table. CP and CG remain fixed geometry markers."
      : `Silver vertical rocket at Mach ${state.mach.toFixed(2)} and angle of attack ${angle(state.aoa)}, with available aerodynamic effect arrows. CP and CG are fixed geometry markers.`;
    renderTable(m);
    $("live-region").textContent = `${s.title}. ${s.detail}`;
  }
  function renderTable(m) {
    const key = state.editKey,
      cur = m.base[key];
    $("table-title").textContent = `${key} · Mach × AoA`;
    const html = `<thead><tr><th>Mach ↓ / α →</th>${aoaAxis.map((a) => `<th>${angle(a)}</th>`).join("")}</tr></thead><tbody>${machAxis
      .map(
        (mach, r) =>
          `<tr><th>M ${mach.toFixed(1)}</th>${aoaAxis
            .map((aoa, c) => {
              const hi = cur && cur.mi.includes(r) && cur.ai.includes(c),
                exact =
                  Math.abs(state.mach - mach) < 1e-6 &&
                  Math.abs(state.aoa - aoa) < 1e-6;
              return `<td class="${hi ? "interpolation " : ""}${exact ? "current-node" : ""}"><button type="button" data-mach="${mach}" data-aoa="${aoa}">${tables[key][r][c].toFixed(3)}</button></td>`;
            })
            .join("")}</tr>`,
      )
      .join("")}</tbody>`;
    $("source-table").innerHTML = html;
    $("table-note").textContent = cur
      ? "The highlighted four cells are used for this operating point. No extrapolation."
      : "No interpolation · no extrapolation";
    $("source-table")
      .querySelectorAll("button[data-mach]")
      .forEach((btn) =>
        btn.addEventListener("click", () => {
          state.mach = Number(btn.dataset.mach);
          state.aoa = Number(btn.dataset.aoa);
          state.edits = { CA: null, CN: null, CM: null };
          state.rawInvalid = false;
          render(model());
        }),
      );
  }
  function setCondition(key, raw) {
    const n = Number(raw);
    if (!finite(n)) return;
    const bounds =
      key === "mach" ? [0, 5] : key === "aoa" ? [-10, 15] : [-5, 5];
    state[key] = clamp(n, bounds[0], bounds[1]);
    state.edits = { CA: null, CN: null, CM: null };
    state.rawInvalid = false;
    render(model());
  }
  [
    ["mach", $("mach-range"), $("mach-number")],
    ["aoa", $("aoa-range"), $("aoa-number")],
    ["beta", $("beta-range"), $("beta-number")],
  ].forEach(([key, range, num]) => {
    range.addEventListener("input", () => setCondition(key, range.value));
    num.addEventListener("input", () => setCondition(key, num.value));
  });
  $("edit-key").addEventListener("change", (e) => {
    state.editKey = e.target.value;
    state.rawInvalid = false;
    render(model());
  });
  $("edit-value").addEventListener("input", (e) => {
    const raw = e.target.value;
    if (raw.trim() === "" || !finite(Number(raw))) {
      state.rawInvalid = true;
      state.edits[state.editKey] = null;
    } else {
      state.rawInvalid = false;
      state.edits[state.editKey] = Number(raw);
    }
    render(model());
  });
  $("reset-edit").addEventListener("click", () => {
    state.edits = { CA: null, CN: null, CM: null };
    state.rawInvalid = false;
    render(model());
  });
  render(model());
  if (window.matchMedia("(max-width: 760px)").matches) {
    document
      .querySelector(".wizard button.active")
      ?.scrollIntoView({ block: "nearest", inline: "center" });
  }
})();
