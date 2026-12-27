// Sun page: where the sun passes at the place of a panel (NOAA's equations, from Meeus), on a diagram and over the phone's camera.
(() => {
  const RAD = Math.PI / 180, ZONE = "Europe/Brussels";
  const sin = (d) => Math.sin(d * RAD), cos = (d) => Math.cos(d * RAD);
  const turn = (d) => ((d % 360) + 360) % 360, wrap = (d) => turn(d + 180) - 180;

  // hour angle and declination of the sun at `t` (Unix seconds), degrees
  function sun(t, lon) {
    const days = t / 86400 - 10957.5, T = days / 36525;         // since J2000.0
    const M = 357.52911 + T * (35999.05029 - 0.0001537 * T), node = 125.04 - 1934.136 * T;
    const centre = sin(M) * (1.914602 - T * (0.004817 + 0.000014 * T)) + sin(2 * M) * (0.019993 - 0.000101 * T) + sin(3 * M) * 0.000289;
    const L = 280.46646 + T * (36000.76983 + 0.0003032 * T) + centre - 0.00569 - 0.00478 * sin(node);
    const tilt = 23.439291 - 0.0130042 * T + 0.00256 * cos(node);
    const ascension = Math.atan2(cos(tilt) * sin(L), cos(L)) / RAD;
    const sidereal = 280.46061837 + 360.98564736629 * days - 0.00478 * sin(node) * cos(tilt);
    return { hour: wrap(sidereal + lon - ascension), dec: Math.asin(sin(tilt) * sin(L)) / RAD };
  }

  // azimuth clockwise from true north, true height, and `up`, the height as seen through the air (Saemundsson)
  function position(t, lat, lon) {
    const { hour, dec } = sun(t, lon);
    const el = Math.asin(sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(hour)) / RAD;
    const az = turn(Math.atan2(-sin(hour) * cos(dec), sin(dec) * cos(lat) - cos(dec) * sin(lat) * cos(hour)) / RAD);
    const h = Math.max(el, -1);
    return { t, az, el, up: el + 1.02 / 60 / Math.tan((h + 10.3 / (h + 5.11)) * RAD) };
  }

  const clock = new Intl.DateTimeFormat("en-GB", { timeZone: ZONE, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
  function offset(t) {
    const p = Object.fromEntries(clock.formatToParts(t * 1000).map(({ type, value }) => [type, +value]));
    return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000 - Math.floor(t);
  }
  const today = (now) => new Date((now + offset(now)) * 1000).toISOString().slice(0, 10);
  // the clocks change at 01:00 UTC, after midnight in Belgium: the offset at 00:00 UTC is still the one of local midnight
  const midnight = (date) => { const t = Date.parse(`${date}T00:00Z`) / 1000; return t - offset(t); };

  // one day at one place: sunrise, noon and sunset, then the path every five minutes
  function dayOf(date, lat, lon) {
    let noon = midnight(date) + 43200;
    for (let i = 0; i < 3; i++) noon -= sun(noon, lon).hour * 240;
    const edge = (night) => {                                   // upper limb on a flat horizon: 0.833 degrees below it
      let low = night, high = noon;
      while (Math.abs(high - low) > 1) { const mid = (low + high) / 2; if (position(mid, lat, lon).el > -0.833) high = mid; else low = mid; }
      return high;
    };
    const rise = edge(noon - 43200), set = edge(noon + 43200), path = [];
    for (let t = rise; t < set; t += 300) path.push(position(t, lat, lon));
    path.push(position(set, lat, lon));
    return { date, rise, noon, set, path, hours: Array.from({ length: Math.floor(set / 3600) - Math.ceil(rise / 3600) + 1 }, (_, i) => position((Math.ceil(rise / 3600) + i) * 3600, lat, lon)) };
  }

  // when and how high the sun passes over the direction `az`, null when it does not that day
  function over(path, az) {
    const i = path.findIndex((p) => p.az >= az);
    if (i < 1) return null;
    const [a, b] = [path[i - 1], path[i]], u = (az - a.az) / (b.az - a.az);
    return { t: a.t + u * (b.t - a.t), up: a.up + u * (b.up - a.up) };
  }

  // does something that stands as high as `el` in the direction `az` hide the sun? `margin`: what north may be wrong by, `tilt`: the height
  const TILT = 2;                                               // degrees a phone's level is usually good to
  function shade(path, az, el, margin, tilt = TILT) {
    const seen = path.filter((p) => Math.abs(p.az - az) <= margin).map((p) => p.up), at = over(path, az);
    if (at) seen.push(at.up);
    if (!seen.length) return { kind: "none" };
    return { kind: !at ? "close" : el > Math.max(...seen) + tilt ? "hidden" : el < Math.min(...seen) - tilt ? "free" : "close", up: at?.up,
      from: (over(path, az - margin) ?? path[0]).t, to: (over(path, az + margin) ?? path.at(-1)).t };
  }

  // from magnetic to true north, degrees east: a fit of the World Magnetic Model 2025 (good until 2030) within 0.1 on 49-52 N, 2-7 E
  const declination = (t, lon) => 2.69 + 0.28 * (lon - 4.5) + 0.15 * (t / 31557600 + 1970 - 2027);

  // The phone's axes on the ground (W3C Device Orientation, Z-X'-Y''): rows east, north, up; columns right edge, top edge, out of the screen
  function attitude(alpha, beta, gamma) {
    const [a, b, c] = [alpha, beta, gamma], [sa, ca, sb, cb, sc, cc] = [sin(a), cos(a), sin(b), cos(b), sin(c), cos(c)];
    return [[ca * cc - sa * sb * sc, -cb * sa, cc * sa * sb + ca * sc], [cc * sa + ca * sb * sc, ca * cb, sa * sc - ca * cc * sb], [-cb * sc, sb, cb * cc]];
  }
  const heading = (R, column, sign) => turn(Math.atan2(sign * R[0][column], sign * R[1][column]) / RAD);
  // where the rear camera points, from the sensors' own north
  const aim = (R) => ({ az: heading(R, 2, -1), el: Math.asin(Math.min(1, Math.max(-1, -R[2][2]))) / RAD });
  // iOS turns from an arbitrary direction and gives the compass apart, for the top edge: it reads well only while the phone leans back
  const topEdge = (R) => (R[2][2] > 0.35 && Math.hypot(R[0][1], R[1][1]) > 0.35 ? heading(R, 1, 1) : null);

  // a direction of the sky on the screen, in focal lengths from its centre (right, down); null behind the phone. `yaw`: true less sensors' azimuth
  function project(R, az, el, yaw, screenAngle) {
    const v = [sin(az - yaw) * cos(el), cos(az - yaw) * cos(el), sin(el)];
    const [x, y, z] = [0, 1, 2].map((k) => R[0][k] * v[0] + R[1][k] * v[1] + R[2][k] * v[2]);
    if (z > -0.1) return null;
    return [(x * cos(screenAngle) - y * sin(screenAngle)) / -z, (x * sin(screenAngle) + y * cos(screenAngle)) / z];
  }

  globalThis.solar = { position, dayOf, over, shade, declination, midnight, today, attitude, aim, topEdge, project };      // tests/js/solar.mjs
  if (!globalThis.document) return;

  const T = (s) => SOLAR_MESSAGES[s] || s;
  const $ = (id) => document.getElementById(id);
  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const LOCALE = { fr: "fr-BE", nl: "nl-BE", en: "en-GB" }[PAGE_LANG];
  const said = (options) => { const format = new Intl.DateTimeFormat(LOCALE, { timeZone: ZONE, ...options }); return (t) => format.format(t * 1000); };
  const minute = said({ hour: "2-digit", minute: "2-digit" }), time = (t) => minute(Math.round(t / 60) * 60), dayName = said({ day: "numeric", month: "long" }), dayShort = said({ day: "numeric", month: "short" }), hourName = said({ hour: "numeric" });
  const number = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const deg = (value) => `${number.format(value)}°`;
  const POINTS = [T("N"), T("NE"), T("E"), T("SE"), T("S"), T("SW"), T("W"), T("NW")];
  const point = (az) => POINTS[Math.round(az / 45) % 8];
  const now = () => Date.now() / 1000;
  const say = (kind, text) => { $("so-state").dataset.kind = kind; $("so-state").textContent = text; };

  let place, day, others;                                       // [lat, lon], the chosen day and the reference days around it

  function choose() {
    const own = $("so-place").value === "", free = $("so-day").value === "";
    if (own && !$("so-lat").value && place) [$("so-lat").value, $("so-lon").value] = place;
    if (free && !$("so-date").value) $("so-date").value = day.date;
    for (const field of document.querySelectorAll(".so-exact")) field.hidden = !own;
    $("so-other").hidden = !free;
    const wrong = own && !($("so-lat").checkValidity() && $("so-lon").checkValidity()) ? T("Latitude 49 to 52, longitude 2 to 7: the tool covers Belgium and its surroundings.")
      : free && !$("so-date").checkValidity() ? T("Choose a date between 2020 and 2039.") : "";
    $("so-view").hidden = !!wrong;                              // never the figures of another place under an error
    say(wrong && "error", wrong);
    if (wrong) return;
    place = own ? [+$("so-lat").value, +$("so-lon").value] : $("so-place").value.split(",").map(Number);
    const date = today(now()), kind = $("so-day").value, year = date.slice(0, 4);
    day = dayOf(free ? $("so-date").value : kind === "today" ? date : `${year}-${kind}`, ...place);
    others = ["12-21", "03-20", "06-21"].map((d) => `${year}-${d}`).filter((d) => d !== day.date).map((d) => dayOf(d, ...place));
    show();
  }

  const svg = (name, attributes, text) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    node.textContent = text ?? "";
    return node;
  };
  const X = (az) => (az - 40) / 280 * 1000, Y = (up) => 505 - Math.max(up, 0) / 65 * 480;
  const line = (path) => "M" + path.map((p) => `${X(p.az).toFixed(1)} ${Y(p.up).toFixed(1)}`).join("L");

  function show() {
    const { rise, set, noon, path, hours } = day, chart = $("so-chart"), step = $("so-step"), high = position(noon, ...place).up;
    const minutes = Math.round((set - rise) / 60), name = dayName(noon);
    $("so-rise").textContent = time(rise);
    $("so-sunset").textContent = time(set);
    $("so-long").textContent = fill(T("{h} h {min}"), { h: Math.floor(minutes / 60), min: String(minutes % 60).padStart(2, "0") });
    $("so-top").textContent = deg(high);
    $("so-title").textContent = name;
    const drawn = [20, 40, 60].flatMap((up) => [svg("path", { class: "is-grid", d: `M0 ${Y(up)}H1000` }), svg("text", { x: 8, y: Y(up) - 8 }, `${up}°`)]);
    for (const az of [90, 135, 180, 225, 270]) drawn.push(svg("path", { class: "is-grid", d: `M${X(az)} 10V505` }), svg("text", { x: X(az), y: 546, "text-anchor": "middle" }, point(az)));
    drawn.push(svg("path", { d: "M0 505H1000" }));
    for (const other of others) {
      const top = position(other.noon, ...place);
      drawn.push(svg("path", { class: "is-other", d: line(other.path) }));
      if (Math.abs(top.up - high) > 8) drawn.push(svg("text", { x: X(180), y: Y(top.up) - 12, "text-anchor": "middle" }, dayShort(other.noon)));
    }
    drawn.push(svg("path", { class: "is-day", d: line(path) }));
    for (const p of hours) {
      const minor = new Date((p.t + offset(p.t)) * 1000).getUTCHours() % 3 ? "is-minor" : "", side = p.az < 150 ? -1 : p.az > 210 ? 1 : 0;   // outside the curve
      drawn.push(svg("circle", { class: "is-hour", cx: X(p.az), cy: Y(p.up), r: 5 }),
        svg("text", { class: minor, x: X(p.az) + 14 * side, y: Y(p.up) - (side ? 6 : 22), "text-anchor": ["end", "middle", "start"][side + 1] }, hourName(p.t)));
    }
    const dot = svg("circle", { class: "is-sun", r: 15 });
    chart.replaceChildren(...drawn, dot);
    $("so-hours").replaceChildren(...[path[0], ...hours, path.at(-1)].map((p) => {
      const row = document.createElement("tr");
      for (const [i, text] of [time(p.t), `${Math.round(p.az)}° ${point(p.az)}`, deg(Math.max(p.up, 0))].entries()) {
        const cell = document.createElement("td");
        cell.textContent = text;
        if (i) cell.className = "is-number";
        row.append(cell);
      }
      return row;
    }));
    step.max = Math.floor((set - rise) / 300);
    const from = day.date === today(now()) && now() > rise && now() < set ? now() : noon;
    step.value = Math.round((from - rise) / 300);
    step.oninput = () => {
      const p = path[+step.value];
      const text = fill(T("{time}: the sun is at {az}° ({point}), {up} above the horizon."), { time: time(p.t), az: Math.round(p.az), point: point(p.az), up: deg(Math.max(p.up, 0)) });
      dot.setAttribute("cx", X(p.az));
      dot.setAttribute("cy", Y(p.up));
      $("so-now").textContent = text;
      step.setAttribute("aria-valuetext", text);
      $("so-prev").disabled = +step.value === 0;
      $("so-next").disabled = +step.value === +step.max;
    };
    chart.setAttribute("aria-label", fill(T("The sun's path on {day}: it rises at {rise} at {from}°, stands highest at {noon} at {up}, and sets at {set} at {to}°."),
      { day: name, rise: time(rise), from: Math.round(path[0].az), noon: time(noon), up: deg(high), set: time(set), to: Math.round(path.at(-1).az) }));
    step.oninput();
  }

  function locate() {
    if (!navigator.geolocation) return say("error", T("This browser gives no position: choose a town or type the coordinates."));
    say("wait", T("Looking for your position…"));
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      $("so-place").value = "";
      $("so-lat").value = coords.latitude.toFixed(4);
      $("so-lon").value = coords.longitude.toFixed(4);
      choose();
      if (!$("so-view").hidden) say("done", T("Position found. It stays on this device."));
    }, () => say("error", T("No position: allow it in the browser, choose a town or type the coordinates.")), { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 });
  }

  // ---- over the camera ----
  const COMPASS = 15;                                           // degrees a phone's compass is trusted to at best: studies measure 10 in the open, 30 near metal
  const view = {};

  function sensed(event) {
    if (event.alpha == null || event.beta == null || event.gamma == null) return;       // a browser without the sensors sends one empty event
    const R = attitude(event.alpha, event.beta, event.gamma), top = topEdge(R);
    if (event.absolute === true || event.type === "deviceorientationabsolute") view.magnetic = R;
    else view.gyro = R;
    if (event.webkitCompassAccuracy >= 0 && top != null) {      // -1: no compass, and a heading of 0 that means nothing
      const seen = wrap(event.webkitCompassHeading - top);
      view.north = view.north == null ? seen : view.north + 0.1 * wrap(seen - view.north);
      view.error = Math.max(event.webkitCompassAccuracy, COMPASS);
    }
    view.first?.();
  }

  // Android sends two attitudes: one from magnetic north, and one from the gyroscope alone, whose north means nothing but which the
  // metal around does not bend. The first until north is set, the second from then on. iOS sends only the second.
  const attitudeNow = () => (view.set ? view.gyro ?? view.magnetic : view.magnetic ?? view.gyro);
  // what turns its azimuth into the true one, and how far it may be wrong
  function north() {
    if (view.set) return view.set;
    if (!view.magnetic && view.north == null) return null;
    return { yaw: (view.magnetic ? 0 : view.north) + declination(now(), place[1]), error: view.magnetic ? COMPASS : view.error, how: T("compass") };
  }

  // `miss`: how far the height read is from the one expected, when it is known
  function setNorth(az, el, how, miss = 0) {
    const tilt = Math.max(TILT, miss);
    // a miss on the screen is more in azimuth when the direction is high; then the drift, or the compass's own curve
    view.set = { error: Math.ceil(tilt / cos(Math.min(el, 80))) + (view.gyro ? 2 : 8), how, tilt };
    view.set.yaw = wrap(az - aim(attitudeNow()).az);
    view.note = "";
    $("so-north").open = false;
  }

  function sky() {
    if (!$("so-ar").open) return;
    requestAnimationFrame(sky);
    const canvas = $("so-sky"), video = $("so-video"), W = canvas.clientWidth, H = canvas.clientHeight, scale = Math.min(devicePixelRatio, 2);
    if (canvas.width !== Math.round(W * scale) || canvas.height !== Math.round(H * scale)) [canvas.width, canvas.height] = [Math.round(W * scale), Math.round(H * scale)];
    const pen = canvas.getContext("2d"), R = attitudeNow(), to = north(), seen = aim(R);
    // the picture covers the screen: its long side spans the angle of the lens
    const [w, h] = video.videoWidth ? [video.videoWidth, video.videoHeight] : [W, H];
    const focal = Math.max(W / w, H / h) * Math.max(w, h) / 2 / Math.tan($("so-lens").value / 2 * RAD);
    const at = (az, el) => { const p = project(R, az, el, to.yaw, window.orientation ?? screen.orientation?.angle ?? 0); return p && [W / 2 + p[0] * focal, H / 2 + p[1] * focal]; };
    const stroke = (points, color, width) => {
      pen.beginPath();
      let on = false;
      for (const p of points) { if (p) pen[on ? "lineTo" : "moveTo"](...p); on = !!p; }
      for (const [style, extra] of [["#000", 3], [color, 0]]) { pen.strokeStyle = style; pen.lineWidth = width + extra; pen.stroke(); }
    };
    const write = (text, p, dy) => { pen.strokeStyle = "#000"; pen.lineWidth = 4; pen.strokeText(text, p[0], p[1] + dy); pen.fillStyle = "#fff"; pen.fillText(text, p[0], p[1] + dy); };
    pen.setTransform(scale, 0, 0, scale, 0, 0);
    pen.clearRect(0, 0, W, H);
    pen.font = "650 15px Chirp, system-ui, sans-serif";
    pen.textAlign = "center";
    pen.lineJoin = "round";
    if (to) {
      stroke(Array.from({ length: 73 }, (_, i) => at(i * 5, 0)), "#fff", 1);
      for (let az = 0; az < 360; az += 45) { const p = at(az, 0); if (p) write(point(az), p, 20); }
      for (const other of others) stroke(other.path.map((p) => at(p.az, p.up)), "#fff", 1.5);
      stroke(day.path.map((p) => at(p.az, p.up)), "#fdda24", 4);
      const sunNow = position(now(), ...place), p = sunNow.up > 0 && at(sunNow.az, sunNow.up);
      if (p) { pen.beginPath(); pen.arc(...p, 18, 0, 7); for (const [style, width] of [["#000", 5], ["#fdda24", 2]]) { pen.strokeStyle = style; pen.lineWidth = width; pen.stroke(); } write(T("Sun now"), p, 36); }
      for (const p of day.hours) {
        const dot = at(p.az, p.up);
        if (!dot) continue;
        pen.beginPath(); pen.arc(...dot, 5, 0, 7); pen.fillStyle = "#fdda24"; pen.strokeStyle = "#000"; pen.lineWidth = 3; pen.stroke(); pen.fill();
        write(time(p.t), dot, -12);
      }
      // how far north may be wrong, under the cross where the page is read
      const across = turn(seen.az + to.yaw), ends = [-to.error, to.error].map((by) => at(across + by, seen.el));
      if (ends[0] && ends[1]) {
        const y = H / 2 + 44;
        stroke([[ends[0][0], y - 6], [ends[0][0], y], [ends[1][0], y], [ends[1][0], y - 6]], "#fff", 1.5);
        write(`± ${Math.round(to.error)}°`, [W / 2, y], 20);
      }
    }
    for (const arm of [[[-26, 0], [-7, 0]], [[7, 0], [26, 0]], [[0, -26], [0, -7]], [[0, 7], [0, 26]]]) stroke(arm.map(([x, y]) => [W / 2 + x, H / 2 + y]), "#fff", 2);

    if (performance.now() - (view.told ?? -1e3) < 250) return;  // text nobody can read at 60 images a second
    view.told = performance.now();
    const up = position(now(), ...place).up > 0;
    $("so-sun").disabled = !up;
    $("so-how").textContent = up ? T("Aim the cross at the sun, on the screen, then press the button. Or type the bearing of a landmark first, then aim at it and press its button.")
      : T("The sun is down: type the bearing of a landmark first, then aim at it and press its button.");
    const note = view.note || (to ? "" : view.tilts ? T("Lean the phone back, almost flat, for a second: its compass reads best there.") : T("This phone does not know where north is: set it below."));
    if ($("so-say").textContent !== note) $("so-say").textContent = note;      // a status: only a change is announced
    if (!to) { $("so-verdict").textContent = $("so-aim").textContent = ""; return; }
    const az = turn(seen.az + to.yaw), what = shade(day.path, az, seen.el, to.error, to.tilt), sure = view.set || what.kind === "none" || what.kind === "close";
    $("so-verdict").textContent = seen.el < 0 ? T("Aim at the top of what could hide the sun.") : `${fill({
      none: T("{day}: the sun does not pass in this direction."),
      hidden: T("{day}: the sun passes here between {from} and {to}, about {up} high. What reaches the cross hides it."),
      free: T("{day}: the sun passes here between {from} and {to}, about {up} high. What stops at the cross does not hide it."),
      close: T("{day}: too close to tell, with north at ± {error}°."),
    }[what.kind], { day: dayName(day.noon), from: time(what.from ?? 0), to: time(what.to ?? 0), up: deg(what.up ?? 0), error: Math.round(to.error) })}${sure ? "" : ` ${T("By the compass alone, which metal bends: set north to be sure.")}`}`;
    $("so-aim").textContent = fill(T("Cross: {az}° {point}, {el}° high. North: {how}, ± {error}°."), { az: Math.round(az), point: point(az), el: Math.round(seen.el), how: to.how, error: Math.round(to.error) });
  }

  async function look() {
    if (view.busy || $("so-view").hidden) return;
    view.busy = true;
    say("wait", T("Waiting for the phone's sensors…"));
    Object.assign(view, { magnetic: null, gyro: null, north: null, set: null, note: "", told: null, tilts: false });
    const events = ["deviceorientationabsolute", "deviceorientation"];
    try {
      // iOS asks only from the tap itself: before anything is awaited
      await globalThis.DeviceOrientationEvent?.requestPermission?.().catch(() => {});      // refused or not, only the events tell
      for (const name of events) addEventListener(name, sensed);
      const first = await new Promise((done) => { view.first = () => done(true); setTimeout(done, 3000, false); });
      if (!first) {
        for (const name of events) removeEventListener(name, sensed);
        return say("warn", T("This device does not say where it points. On a phone, reload the page and allow the motion sensors. The diagram below works everywhere."));
      }
    } finally {
      view.busy = false;
      view.first = null;
    }
    say("", "");
    view.tilts = "webkitCompassHeading" in DeviceOrientationEvent.prototype;
    const dialog = $("so-ar"), video = $("so-video");
    let stream, lock, closed = false;                           // of this opening: a second one may start while the phone still asks for the first
    const release = () => { stream?.getTracks().forEach((track) => track.stop()); lock?.release(); };
    // the sensors stop with a hidden page, and the gyroscope starts again from another direction: the north set would be false
    const hide = () => { if (document.visibilityState === "hidden") { dialog.close(); say("warn", T("The camera view closed because the page was hidden. Open it again, and set north again.")); } };
    document.addEventListener("visibilitychange", hide);
    dialog.onclose = () => {
      closed = true;
      for (const name of events) removeEventListener(name, sensed);
      document.removeEventListener("visibilitychange", hide);
      release();
      video.srcObject = null;
    };
    $("so-ar-title").textContent = dayName(day.noon);
    dialog.showModal();
    sky();
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } } });
      if (closed) return release();
      video.srcObject = stream;
      await video.play();
    } catch {
      if (closed) return;
      view.note = T("No picture: allow the camera for this site. The cross and the drawing work without it.");
    }
    lock = await navigator.wakeLock?.request("screen").catch(() => null);
    if (closed) release();
  }

  for (const id of ["so-place", "so-day", "so-lat", "so-lon", "so-date"]) $(id).onchange = choose;
  for (const [id, by] of [["so-prev", -3], ["so-next", 3]]) $(id).onclick = () => { $("so-step").value = +$("so-step").value + by; $("so-step").oninput(); };
  $("so-here").onclick = locate;
  $("so-open").onclick = look;
  $("so-close").onclick = () => $("so-ar").close();
  $("so-sun").onclick = () => {
    const sunNow = position(now(), ...place), from = aim(attitudeNow());
    const miss = Math.abs(sunNow.up - from.el);
    if (miss > 5) view.note = fill(T("The phone points {el}° high and the sun is {up}° high: aim again."), { el: Math.round(from.el), up: Math.round(sunNow.up) });
    else setNorth(sunNow.az, sunNow.up, T("set on the sun"), miss);
  };
  // no form: Enter would set it while the hand still holds the keyboard, not the aim
  $("so-mark").onclick = () => { if ($("so-bearing").reportValidity()) setNorth(+$("so-bearing").value, aim(attitudeNow()).el, T("set on a landmark")); };
  choose();
})();
