"use strict";

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

// Crea elementos con textContent (nunca innerHTML): el texto de otros usuarios no puede inyectar HTML.
const h = (tag, props = {}, ...hijos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  e.append(...hijos.flat().filter((x) => x != null && x !== false));
  return e;
};

const dinero = (n) => "$" + Number(n).toLocaleString("es-CO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const reloj = (s) => String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
const puntaje = (n) => (n >= 75 ? "alto" : n >= 50 ? "medio" : "bajo");
const chip = (texto, clase = "") => h("span", { class: "chip " + clase }, texto);

const ESTADOS = { espera: "En espera", activa: "En curso", finalizada: "Finalizada", cancelada: "Detenida" };
const MODOS = { comprador: "Comprador", vendedor: "Vendedor", visitante: "Visitante" };
const DURACIONES = [[30, "30 segundos"], [60, "1 minuto"], [120, "2 minutos"], [300, "5 minutos"],
                    [600, "10 minutos"], [1800, "30 minutos"], [3600, "1 hora"]];
const GENEROS = [["", "Todos"], ["action", "Acción"], ["indie", "Indie"], ["adventure", "Aventura"],
                 ["role-playing-games-rpg", "RPG"], ["strategy", "Estrategia"], ["shooter", "Disparos"],
                 ["casual", "Casual"], ["simulation", "Simulación"], ["puzzle", "Puzzle"],
                 ["platformer", "Plataformas"], ["racing", "Carreras"], ["sports", "Deportes"], ["fighting", "Lucha"]];

const S = { token: null, nombre: null, modo: null, modoElegido: null, sala: null, estado: null, vista: "salas",
            salas: [], es: null, duracion: 60, precio: null, estados: {},
            cat: { q: "", genero: "", pagina: 1, hayMas: false, items: [], cargando: false, req: 0 } };

// ---------- red ----------
async function post(ruta, cuerpo) {
  const r = await fetch(ruta, { method: "POST",
    headers: { "Content-Type": "application/json", "X-Token": S.token || "" },
    body: JSON.stringify(cuerpo) });
  return r.json();
}
const accion = (cuerpo) => post("/api/accion", cuerpo).catch(() => toast("No se pudo contactar al servidor", true));

let tToast;
function toast(texto, malo = false) {
  const t = $("#toast");
  t.textContent = texto;
  t.className = malo ? "malo" : "";
  t.hidden = false;
  clearTimeout(tToast);
  tToast = setTimeout(() => (t.hidden = true), 3800);
}

// ---------- piezas comunes ----------
const colorDe = (n) => { let x = 0; for (const c of n) x = (x * 31 + c.charCodeAt(0)) % 360; return `hsl(${x} 50% 34%)`; };
const avatar = (n) => h("span", { class: "avatar", style: `background:${colorDe(n)}` }, (n.trim()[0] || "?").toUpperCase());

function imagen(url, alt) {
  const vacio = () => h("div", { class: "foto-vacia" }, "Sin imagen");
  if (!url) return vacio();
  return h("img", { src: url, alt, loading: "lazy", referrerpolicy: "no-referrer",
    onerror: (e) => {
      const i = e.target;
      if (i.src.includes("/media/crop/600/400/")) i.src = i.src.replace("/media/crop/600/400/", "/media/");
      else i.replaceWith(vacio());
    } });
}

// ---------- pantallas: inicio, cuenta y aplicación ----------
function pantalla(nombre) {
  $("#inicio").hidden = nombre !== "inicio";
  $("#auth").hidden = nombre !== "auth";
  $("#app").hidden = nombre !== "app";
  window.scrollTo(0, 0);
}

async function elegirModo(modo) {
  if (modo === "visitante") {
    let r;
    try { r = await post("/api/visitante", {}); } catch { return toast("No se pudo contactar al servidor", true); }
    if (r.ok) iniciarSesion(r);
    return;
  }
  S.modoElegido = modo;
  $("#auth-titulo").textContent = "Entrar como " + modo;
  errorAuth("");
  pestana("login");
  pantalla("auth");
  prepararGoogle();
}
$$("[data-modo]").forEach((b) => b.addEventListener("click", () => elegirModo(b.dataset.modo)));
$("#auth-volver").addEventListener("click", () => pantalla("inicio"));

function pestana(cual) {
  for (const t of ["login", "registro"]) {
    $("#tab-" + t).setAttribute("aria-selected", String(t === cual));
    $("#form-" + t).hidden = t !== cual;
  }
  errorAuth("");
}
$("#tab-login").addEventListener("click", () => pestana("login"));
$("#tab-registro").addEventListener("click", () => pestana("registro"));

const errorAuth = (texto) => ($("#auth-error").textContent = texto);

async function enviarAuth(ruta, cuerpo) {
  errorAuth("");
  let r;
  try { r = await post(ruta, cuerpo); } catch { return errorAuth("No se pudo contactar al servidor."); }
  if (!r.ok) return errorAuth(r.texto);
  $("#form-login").reset();
  $("#form-registro").reset();
  iniciarSesion(r);
}
$("#form-login").addEventListener("submit", (e) => {
  e.preventDefault();
  enviarAuth("/api/login", { usuario: $("#l-usuario").value, clave: $("#l-clave").value, modo: S.modoElegido });
});
$("#form-registro").addEventListener("submit", (e) => {
  e.preventDefault();
  if ($("#r-clave").value !== $("#r-clave2").value) return errorAuth("Las contraseñas no coinciden.");
  enviarAuth("/api/registro", { usuario: $("#r-usuario").value, correo: $("#r-correo").value,
                                clave: $("#r-clave").value, modo: S.modoElegido });
});

// ---------- acceso con Google ----------
let googleListo = false;
async function prepararGoogle() {
  if (googleListo) return;
  const caja = $("#google-btn"), nota = $("#google-nota");
  let id = "";
  try { id = (await (await fetch("/api/config")).json()).google_client_id; } catch { /* sin config */ }
  if (!id) {
    caja.hidden = true;
    nota.hidden = false;
    nota.textContent = "El acceso con Google todavía no está configurado en este servidor.";
    return;
  }
  const s = h("script", { src: "https://accounts.google.com/gsi/client", async: "true", defer: "true" });
  s.onload = () => {
    google.accounts.id.initialize({ client_id: id, callback: (resp) =>
      enviarAuth("/api/login-google", { credential: resp.credential, modo: S.modoElegido }) });
    google.accounts.id.renderButton(caja, { theme: "outline", size: "large", text: "continue_with",
                                            shape: "pill", locale: "es", width: 300 });
    googleListo = true;
  };
  s.onerror = () => {
    caja.hidden = true;
    nota.hidden = false;
    nota.textContent = "No se pudo cargar Google. Revisa tu conexión a internet.";
  };
  document.head.append(s);
}

// ---------- sesión ----------
function iniciarSesion(r) {
  S.token = r.token; S.nombre = r.nombre; S.modo = r.modo;
  sessionStorage.setItem("token", r.token);          // por pestaña: dos pestañas = dos usuarios
  pantalla("app");
  $("#yo").textContent = r.nombre;
  $("#avatar-yo").replaceChildren(avatar(r.nombre));
  $("#rol-yo").textContent = MODOS[r.modo];
  $("#btn-salir-sesion").textContent = r.modo === "visitante" ? "Salir" : "Cerrar sesión";

  const vend = r.modo === "vendedor", vis = r.modo === "visitante";
  $("[data-vista=propia]").hidden = !vend;
  $("#chat-texto").disabled = vis;
  $("#chat-texto").placeholder = vis ? "Crea una cuenta para chatear" : "Escribe un mensaje";
  $("#ayuda-salas").textContent = vend
    ? "Crea una sala desde el catálogo o con un objeto propio. Las salas de otros vendedores solo puedes mirarlas."
    : vis ? "Estás como visitante: puedes mirar las subastas, pero no pujar ni escribir en el chat."
          : "Entra antes de que empiece una subasta para poder pujar. Si ya empezó o terminó, solo la miras.";
  $("#ayuda-catalogo").textContent = vend
    ? "Elige un juego y pulsa Subastar para abrir una sala."
    : "Explora los juegos. Solo los vendedores pueden subastarlos.";
  $("#solo-mio-caja").hidden = vis;
  $("#solo-mio").checked = false;
  $("#solo-mio-texto").textContent = vend ? "Mostrar solo mis ventas" : "Mostrar solo mis compras";
  S.sala = null;
  conectar();
  ver("salas");
}

function cerrarSesion(aviso) {
  if (S.es) S.es.close();
  sessionStorage.removeItem("token");
  S.token = S.sala = S.modo = null;
  pantalla("inicio");
  if (aviso) toast(aviso);
}

$("#btn-salir-sesion").addEventListener("click", async () => {
  try { await post("/api/logout", {}); } catch { /* da igual: igual se cierra aquí */ }
  cerrarSesion();
});

function conectar() {
  if (S.es) S.es.close();
  const es = (S.es = new EventSource("/api/eventos?token=" + encodeURIComponent(S.token)));
  es.onopen = () => estadoConexion(true);
  es.onmessage = (e) => procesar(JSON.parse(e.data));
  es.onerror = () => {
    estadoConexion(false);
    if (es.readyState === EventSource.CLOSED) cerrarSesion("La sesión terminó. Entra de nuevo.");
  };
}

function estadoConexion(ok) {
  const c = $("#conexion");
  c.textContent = ok ? "Conectado" : "Reconectando...";
  c.className = ok ? "ok" : "mal";
}

// ---------- navegación ----------
function ver(vista) {
  S.vista = vista;
  $$("main > section").forEach((s) => (s.hidden = s.id !== "v-" + vista));
  $$("nav button").forEach((b) => b.classList.toggle("activa", b.dataset.vista === vista));
  document.body.classList.toggle("en-sala", vista === "sala");
  window.scrollTo(0, 0);
  if (vista === "catalogo") { cargarEstados(); if (!S.cat.items.length) cargarCatalogo(); }
  if (vista === "inventario") cargarInventario();
}

// ---------- lobby ----------
function renderSalas() {
  const cont = $("#lista-salas");
  cont.replaceChildren();
  if (!S.salas.length) {
    cont.append(h("p", { class: "vacio" }, S.modo === "vendedor"
      ? "No hay salas abiertas. Crea una desde el catálogo o con un objeto propio."
      : "No hay salas abiertas por ahora. Vuelve pronto."));
    return;
  }
  for (const s of S.salas) {
    const texto = s.vendedor === S.nombre ? "Volver a mi sala"
                : S.modo === "comprador" && s.estado === "espera" ? "Unirme a la subasta" : "Mirar";
    cont.append(h("article", { class: "tarjeta" },
      h("div", { class: "foto" }, imagen(s.imagen, s.item), h("span", { class: "lote" }, "Lote " + s.id)),
      h("div", { class: "cuerpo" },
        h("span", { class: "estado " + s.estado }, ESTADOS[s.estado]),
        h("h3", {}, s.item),
        h("p", { class: "meta" }, `Vende ${s.vendedor}. ${s.personas} en la sala.`),
        h("p", { class: "precio" }, dinero(s.lider ? s.actual : s.inicial)),
        h("button", { class: "btn", onclick: () => accion({ tipo: "unirse", sala: s.id }) }, texto))));
  }
}

// ---------- catálogo (RAWG) ----------
function renderGeneros() {
  $("#generos").replaceChildren(...GENEROS.map(([slug, nombre]) =>
    h("button", { type: "button", "aria-pressed": String(S.cat.genero === slug),
      onclick: () => { S.cat.genero = slug; renderGeneros(); cargarCatalogo(); } }, nombre)));
}

async function cargarCatalogo(reiniciar = true) {
  const c = S.cat;
  if (reiniciar) { c.pagina = 1; c.items = []; } else c.pagina++;
  const mia = ++c.req;
  c.cargando = true;
  renderCatalogo();
  try {
    const p = new URLSearchParams({ q: c.q, genero: c.genero, pagina: c.pagina });
    const r = await (await fetch("/api/catalogo?" + p)).json();
    if (mia !== c.req) return;
    c.items = c.items.concat(r.items);
    c.hayMas = r.hay_mas;
    const av = $("#aviso");
    av.hidden = !(r.sin_clave || r.degradado);
    av.textContent = r.sin_clave
      ? "Estás viendo un catálogo de ejemplo. Para usar RAWG, crea el archivo rawg_key.txt con tu clave gratuita de rawg.io/apidocs y reinicia el servidor."
      : "No se pudo consultar RAWG (revisa tu clave o la conexión). Se muestra el catálogo de ejemplo.";
  } catch {
    if (mia === c.req) { if (!reiniciar) c.pagina--; toast("No se pudo cargar el catálogo", true); }
  }
  if (mia === c.req) { c.cargando = false; renderCatalogo(); }
}

async function cargarEstados() {
  try { S.estados = await (await fetch("/api/estados")).json(); } catch { /* se queda con lo anterior */ }
  renderCatalogo();
}

function renderCatalogo() {
  const c = S.cat, cont = $("#lista-catalogo");
  cont.replaceChildren();
  if (c.cargando && !c.items.length) {
    for (let i = 0; i < 8; i++) cont.append(h("div", { class: "tarjeta esqueleto", "aria-hidden": "true" }));
  } else if (!c.items.length) {
    cont.append(h("p", { class: "vacio" }, "No encontramos juegos con esa búsqueda. Prueba con otro nombre o género."));
  }
  for (const i of c.items) {
    const est = S.estados[i.id] || "disponible";
    const texto = { vendido: "Vendido", en_subasta: "En subasta", disponible: "Subastar" }[est];
    const detalle = [i.lanzamiento && "Lanzado en " + i.lanzamiento, i.plataformas.slice(0, 4).join(", ")].filter(Boolean).join(". ");
    cont.append(h("article", { class: "tarjeta" },
      h("div", { class: "foto" }, imagen(i.imagen, i.titulo),
        i.metacritic ? h("span", { class: "puntaje " + puntaje(i.metacritic), title: "Puntaje en Metacritic" }, i.metacritic) : null),
      h("div", { class: "cuerpo" },
        h("h3", {}, i.titulo),
        h("div", { class: "chips" }, i.generos.slice(0, 3).map((g) => chip(g))),
        h("p", { class: "meta" }, detalle),
        S.modo === "vendedor"
          ? h("button", { class: "btn", disabled: est !== "disponible", onclick: () => abrirDialogo(i) }, texto)
          : est !== "disponible" ? chip(texto.replace("Vendido", "Ya vendido")) : null)));
  }
  $("#mas").hidden = !c.hayMas || !c.items.length;
  $("#mas").disabled = c.cargando;
}

let tBuscar;
$("#buscar").addEventListener("input", (e) => {
  clearTimeout(tBuscar);
  tBuscar = setTimeout(() => { S.cat.q = e.target.value.trim(); cargarCatalogo(); }, 400);
});
$("#mas").addEventListener("click", () => cargarCatalogo(false));

let juegoDialogo = null;
function abrirDialogo(i) {
  juegoDialogo = i;
  $("#dlg-titulo").textContent = i.titulo;
  $("#dlg-precio").value = 10;
  $("#dlg").showModal();
}
$("#dlg-form").addEventListener("submit", (e) => {
  if (e.submitter && e.submitter.value === "cancel") return;
  accion({ tipo: "crear_sala", catalogo_id: juegoDialogo.id,
           precio: $("#dlg-precio").value, segundos: $("#dlg-dur").value });
});

// ---------- subasta propia ----------
$("#form-propia").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  accion({ tipo: "crear_sala", item: f.get("item"), desc: f.get("desc"), imagen: f.get("imagen"),
           precio: f.get("precio"), segundos: f.get("segundos") });
});

// ---------- inventario ----------
async function cargarInventario() {
  let r;
  try {
    const mios = $("#solo-mio").checked && S.modo !== "visitante";
    r = await (await fetch("/api/inventario" + (mios ? "?mios=1" : ""), { headers: { "X-Token": S.token || "" } })).json();
  } catch { return toast("No se pudo cargar el inventario", true); }
  $("#inv-cuerpo").replaceChildren(...r.items.map((v) => h("tr", {},
    h("td", {}, h("div", { class: "celda-objeto" }, h("div", { class: "mini" }, imagen(v.imagen, v.item)), v.item)),
    h("td", {}, chip(v.origen === "catalogo" ? "Catálogo" : "Propio")),
    h("td", {}, v.vendedor),
    h("td", {}, v.comprador),
    h("td", { class: "num" }, dinero(v.precio)),
    h("td", {}, v.fecha))));
  $("#tabla-inv").hidden = !r.items.length;
  $("#inv-vacio").hidden = r.items.length > 0;
  $("#inv-total").textContent = r.items.length ? `${r.items.length} vendidos por un total de ${dinero(r.total)}.` : "";
}
$("#solo-mio").addEventListener("change", cargarInventario);

// ---------- sala ----------
function textoRol(rol) {
  if (rol === "vendedor") return "Eres el vendedor de esta sala";
  if (rol === "participante") return "Participas: puedes pujar";
  if (S.modo === "comprador") return "Eres espectador: esta subasta ya había empezado";
  if (S.modo === "visitante") return "Estás mirando como visitante";
  return "Estás mirando la subasta de otro vendedor";
}

function destello(el) {
  el.classList.remove("flash");
  void el.offsetWidth;                                // reinicia la animación
  el.classList.add("flash");
}

function actualizarBarra(restante) {
  const b = $("#s-barra"), activa = S.estado === "activa";
  const pct = S.estado === "espera" ? 100 : activa ? Math.max(0, Math.min(100, (restante / S.duracion) * 100)) : 0;
  b.style.width = pct + "%";
  b.classList.toggle("urgente", activa && restante <= 10);
  b.classList.toggle("quieta", !activa);
}

function renderSala(sub, rol) {
  S.estado = sub.estado;
  S.duracion = sub.duracion;
  $("#s-img").replaceChildren(imagen(sub.imagen, sub.item));
  $("#s-titulo").textContent = sub.item;
  $("#s-vendedor").textContent = `Lote ${sub.id}. Vende ${sub.vendedor}.`;
  const f = sub.ficha;
  $("#s-ficha").replaceChildren(...(f ? [
    ...f.generos.map((g) => chip(g)),
    f.lanzamiento && chip("Lanzado en " + f.lanzamiento),
    f.metacritic && chip("Metacritic " + f.metacritic, puntaje(f.metacritic)),
    f.rating && chip(`Valoración ${Number(f.rating).toFixed(1)}/5`)].filter(Boolean) : []));
  $("#s-desc").textContent = sub.desc || "Sin descripción.";
  $("#s-rol").textContent = textoRol(rol);

  const precio = sub.lider ? sub.actual : sub.inicial;
  $("#s-precio").textContent = dinero(precio);
  if (S.precio !== null && precio !== S.precio) destello($("#s-precio"));
  S.precio = precio;
  $("#s-lider").textContent = sub.lider ? "Va ganando " + sub.lider : "Precio inicial, sin pujas";

  const t = $("#s-tiempo");
  t.classList.toggle("quieto", sub.estado !== "activa");
  if (sub.estado === "espera") t.textContent = `Aún no empieza. Dura ${reloj(sub.duracion)}.`;
  else if (sub.estado === "activa") t.textContent = "Quedan " + reloj(sub.restante);
  else if (sub.estado === "cancelada") t.textContent = "Detenida por el vendedor. Sin ganador.";
  else t.textContent = sub.lider ? `Finalizada. Ganó ${sub.lider}.` : "Finalizada sin pujas.";
  actualizarBarra(sub.restante);

  $("#s-pujas").replaceChildren(...sub.pujas.slice().reverse().map(([n, m, hora]) =>
    h("li", {}, avatar(n), h("span", {}, n), h("b", {}, dinero(m)), h("time", {}, hora))));
  $("#s-asist").replaceChildren(...sub.asistentes.map(([n, r]) =>
    chip(n + (r === "vendedor" ? " (vende)" : r === "espectador" ? " (mira)" : ""), r)));

  const puede = rol === "participante" && sub.estado === "activa";
  $("#puja-monto").disabled = $("#btn-pujar").disabled = !puede;
  $$("#chips-puja button").forEach((b) => (b.disabled = !puede));
  $("#puja-monto").placeholder = puede ? "Mínimo " + dinero(sub.lider ? sub.actual + 0.01 : sub.inicial)
                                       : rol === "participante" ? "Sin pujas por ahora" : "Solo mirando";
  $("#form-puja").hidden = $("#chips-puja").hidden = S.modo !== "comprador";   // solo compradores pujan
  $("#btn-iniciar").hidden = !(rol === "vendedor" && sub.estado === "espera");
  $("#ctrl-vendedor").hidden = rol !== "vendedor";          // solo el vendedor ve estos controles
  $("#btn-detener").disabled = sub.estado !== "activa";
}

function lineaChat(de, texto) {
  const c = $("#chat");
  if (de === "*") c.append(h("p", { class: "sistema" }, texto));
  else c.append(h("p", { class: de === S.nombre ? "mio" : "otro" }, h("b", {}, de === S.nombre ? "Tú" : de), texto));
  c.scrollTop = c.scrollHeight;
}

$("#form-puja").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = parseFloat($("#puja-monto").value);
  if (isNaN(v)) return toast("Escribe un monto válido", true);
  accion({ tipo: "puja", monto: v });
  $("#puja-monto").value = "";
});
$$("#chips-puja button").forEach((b) => b.addEventListener("click", () => {
  $("#puja-monto").value = (S.precio + Number(b.dataset.inc)).toFixed(2);
  $("#puja-monto").focus();
}));
$("#form-chat").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("#chat-texto").value.trim();
  if (t) accion({ tipo: "chat", texto: t });
  $("#chat-texto").value = "";
});
$("#btn-iniciar").addEventListener("click", () => accion({ tipo: "iniciar" }));
$("#btn-salir").addEventListener("click", () => { accion({ tipo: "salir" }); S.sala = null; ver("salas"); });
$("#btn-detener").addEventListener("click", () => {
  if (confirm("¿Detener la subasta en curso? No habrá ganador.")) accion({ tipo: "detener" });
});
$("#btn-cancelar").addEventListener("click", () => {
  if (confirm("¿Cancelar la sala? Todos volverán a la lista de salas.")) accion({ tipo: "cancelar_sala" });
});

// ---------- mensajes del servidor ----------
function procesar(m) {
  switch (m.tipo) {
    case "salas":
      S.salas = m.lista;
      renderSalas();
      if (S.vista === "catalogo") cargarEstados();
      if (S.vista === "inventario") cargarInventario();
      break;
    case "entrar":
      S.sala = m.sala;
      S.precio = null;
      $("#chat").replaceChildren();
      $("#s-pujas").replaceChildren();
      m.chat.forEach(([de, texto]) => lineaChat(de, texto));
      $("#form-propia").reset();
      ver("sala");
      break;
    case "estado":
      if (m.sala.id === S.sala) renderSala(m.sala, m.rol);
      break;
    case "tick":
      if (m.sala === S.sala && S.estado === "activa") {
        $("#s-tiempo").textContent = "Quedan " + reloj(m.restante);
        actualizarBarra(m.restante);
      }
      break;
    case "chat":
      if (m.sala === S.sala) lineaChat(m.de, m.texto);
      break;
    case "sala_cerrada":
      S.sala = null;
      ver("salas");
      toast(m.texto);
      break;
    case "error":
      toast(m.texto, true);
      break;
  }
}

// ---------- arranque ----------
$$("nav button").forEach((b) => b.addEventListener("click", () => ver(b.dataset.vista)));
$$("select.dur").forEach((sel) => DURACIONES.forEach(([v, t]) => sel.append(h("option", { value: v, selected: v === 120 }, t))));
renderGeneros();

(async () => {                                         // si recarga la página, retoma su sesión
  const guardado = sessionStorage.getItem("token");
  if (!guardado) return pantalla("inicio");
  try {
    S.token = guardado;
    const r = await post("/api/login", { token: guardado });
    if (r.ok) return iniciarSesion(r);
  } catch { /* servidor apagado */ }
  S.token = null;
  sessionStorage.removeItem("token");
  pantalla("inicio");
})();
