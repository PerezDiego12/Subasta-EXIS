import socket, threading, json, time, itertools

HOST, PORT = "0.0.0.0", 8000

lock = threading.RLock()       # protege clientes y salas
clientes = {}                  # conn -> {"nombre": str|None, "sala": id|None}
salas = {}                     # id -> dict de la sala
contador = itertools.count(1)

RETENCION = 600                # segundos que una sala finalizada sigue visible (si queda vacía)


# ---------- envío (un JSON por línea) ----------
def enviar(conn, msg):
    try:
        conn.sendall((json.dumps(msg) + "\n").encode())
    except OSError:
        pass


def error(conn, texto):
    enviar(conn, {"tipo": "error", "texto": texto})


# ---------- información de salas ----------
def rol(s, conn):
    if conn is s["vendedor_conn"]:
        return "vendedor"
    return "participante" if conn in s["participantes"] else "espectador"


def restante(s):
    if s["estado"] == "activa":
        return max(0, round(s["fin"] - time.time()))
    return s["duracion"] if s["estado"] == "espera" else 0


def resumen(s):
    """Datos para la lista del lobby."""
    return {"id": s["id"], "item": s["item"], "vendedor": s["vendedor"],
            "estado": s["estado"], "inicial": s["inicial"], "actual": s["actual"],
            "lider": s["lider"], "duracion": s["duracion"], "personas": len(s["miembros"])}


def info_sala(s):
    """Datos completos para quienes están dentro de la sala."""
    d = resumen(s)
    d.update({"desc": s["desc"], "restante": restante(s), "pujas": s["pujas"],
              "asistentes": [[clientes[c]["nombre"], rol(s, c)]
                             for c in s["miembros"] if c in clientes]})
    return d


def difundir_salas():
    lista = [resumen(s) for s in salas.values()]
    for c, i in list(clientes.items()):
        if i["nombre"]:
            enviar(c, {"tipo": "salas", "lista": lista})


def difundir_estado(s):
    info = info_sala(s)
    for c in list(s["miembros"]):
        enviar(c, {"tipo": "estado", "rol": rol(s, c), "sala": info})


def chat_sala(s, de, texto):
    for c in list(s["miembros"]):
        enviar(c, {"tipo": "chat", "sala": s["id"], "de": de, "texto": texto})


def sala_de(conn):
    sid = clientes[conn]["sala"]
    return salas.get(sid) if sid is not None else None


def conectados():
    return ", ".join(i["nombre"] for i in clientes.values() if i["nombre"]) or "nadie"


# ---------- acciones ----------
def fijar_nombre(conn, nombre):
    nombre = str(nombre).strip()[:20]
    with lock:
        en_uso = any(i["nombre"] and i["nombre"].lower() == nombre.lower()
                     for i in clientes.values())
        if not nombre or en_uso:
            return enviar(conn, {"tipo": "error_nombre",
                                 "texto": "Nombre vacío o ya en uso. Elige otro:"})
        clientes[conn]["nombre"] = nombre
        enviar(conn, {"tipo": "ok_nombre", "nombre": nombre})
        enviar(conn, {"tipo": "salas", "lista": [resumen(s) for s in salas.values()]})
        print(f"[+] {nombre} entró | conectados: {conectados()}")


def crear_sala(conn, m):
    try:
        item = str(m["item"]).strip()[:60]
        desc = str(m.get("desc", "")).strip()[:300]
        precio = float(m["precio"])
        seg = int(m["segundos"])
        assert item and precio >= 0 and 5 <= seg <= 3600
    except (KeyError, ValueError, AssertionError):
        return error(conn, "Datos inválidos (duración entre 5 y 3600 s).")
    with lock:
        salir_de_sala(conn)
        sid = next(contador)
        nombre = clientes[conn]["nombre"]
        s = {"id": sid, "item": item, "desc": desc, "inicial": precio, "actual": precio,
             "lider": None, "vendedor": nombre, "vendedor_conn": conn,
             "duracion": seg, "fin": None, "estado": "espera", "pujas": [],
             "miembros": {conn}, "participantes": set(), "cierra": None}
        salas[sid] = s
        clientes[conn]["sala"] = sid
        enviar(conn, {"tipo": "entrar", "sala": sid})
        chat_sala(s, "*", f"Sala creada. Esperando participantes; {nombre} iniciará la subasta.")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {sid}] «{item}» creada por {nombre}")


def unirse(conn, sid):
    with lock:
        s = salas.get(sid)
        if not s:
            return error(conn, "Esa sala ya no existe.")
        if clientes[conn]["sala"] == sid:
            return
        salir_de_sala(conn)
        clientes[conn]["sala"] = sid
        s["miembros"].add(conn)
        # Quien llega ANTES del inicio es participante; después, espectador
        if s["estado"] == "espera" and conn is not s["vendedor_conn"]:
            s["participantes"].add(conn)
        enviar(conn, {"tipo": "entrar", "sala": sid})
        chat_sala(s, "*", f"{clientes[conn]['nombre']} entró como {rol(s, conn)}")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {sid}] {clientes[conn]['nombre']} entró como {rol(s, conn)}")


def cerrar_sala(s, motivo):
    """Expulsa a todos al lobby y elimina la sala."""
    with lock:
        for c in list(s["miembros"]):
            if c in clientes:
                clientes[c]["sala"] = None
            enviar(c, {"tipo": "sala_cerrada", "texto": motivo})
        s["miembros"].clear()
        salas.pop(s["id"], None)
        difundir_salas()
        print(f"[sala {s['id']}] cerrada: {motivo}")


def salir_de_sala(conn):
    with lock:
        info = clientes.get(conn)
        if not info or info["sala"] is None:
            return
        s = salas.get(info["sala"])
        info["sala"] = None
        if not s:
            return
        s["miembros"].discard(conn)
        if s["estado"] == "espera":
            s["participantes"].discard(conn)
            if conn is s["vendedor_conn"]:       # el vendedor se va antes de empezar
                cerrar_sala(s, f"{info['nombre']} cerró la sala «{s['item']}».")
                return
        chat_sala(s, "*", f"{info['nombre']} salió")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {s['id']}] {info['nombre']} salió")


def iniciar(conn):
    with lock:
        s = sala_de(conn)
        if not s:
            return error(conn, "No estás en una sala.")
        if conn is not s["vendedor_conn"]:
            return error(conn, "Solo el vendedor puede iniciar la subasta.")
        if s["estado"] != "espera":
            return error(conn, "La subasta ya fue iniciada.")
        s["estado"] = "activa"
        s["fin"] = time.time() + s["duracion"]
        chat_sala(s, "*", f"¡Comienza la subasta de «{s['item']}»! ({s['duracion']} s)")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {s['id']}] iniciada")


def detener(conn):
    """Emergencia: el vendedor frena la subasta en curso (sin ganador)."""
    with lock:
        s = sala_de(conn)
        if not s or conn is not s["vendedor_conn"]:
            return error(conn, "Solo el vendedor puede detener la subasta.")
        if s["estado"] != "activa":
            return error(conn, "La subasta no está en curso.")
        s["estado"] = "cancelada"
        s["cierra"] = time.time() + RETENCION
        chat_sala(s, "*", "El vendedor detuvo la subasta. No hay ganador.")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {s['id']}] detenida por el vendedor")


def cancelar_sala(conn):
    """El vendedor cierra la sala por completo (en cualquier estado)."""
    with lock:
        s = sala_de(conn)
        if not s or conn is not s["vendedor_conn"]:
            return error(conn, "Solo el vendedor puede cancelar la sala.")
        cerrar_sala(s, f"El vendedor canceló la sala «{s['item']}».")


def pujar(conn, m):
    try:
        monto = float(m["monto"])
    except (KeyError, ValueError):
        return error(conn, "Monto inválido.")
    with lock:
        s = sala_de(conn)
        if not s:
            return error(conn, "No estás en una sala.")
        r = rol(s, conn)
        if r == "vendedor":
            return error(conn, "No puedes pujar en tu propia subasta.")
        if r == "espectador":
            return error(conn, "Eres espectador: solo quienes entraron antes del inicio pueden pujar.")
        if s["estado"] != "activa" or s["fin"] - time.time() <= 0:
            return error(conn, "La subasta no está en curso.")
        sin_pujas = s["lider"] is None
        if (sin_pujas and monto < s["inicial"]) or (not sin_pujas and monto <= s["actual"]):
            return error(conn, f"Tu puja debe superar ${s['actual']:,.2f}"
                               if not sin_pujas else
                               f"La puja mínima es ${s['inicial']:,.2f}")
        nombre = clientes[conn]["nombre"]
        s["actual"], s["lider"] = monto, nombre
        s["pujas"] = (s["pujas"] + [[nombre, monto, time.strftime("%H:%M:%S")]])[-30:]
        chat_sala(s, "*", f"{nombre} pujó ${monto:,.2f}")
        difundir_estado(s)
        difundir_salas()


def chatear(conn, texto):
    texto = str(texto).strip()[:300]
    with lock:
        s = sala_de(conn)
        if s and texto:
            chat_sala(s, clientes[conn]["nombre"], texto)


# ---------- reloj ----------
def reloj():
    while True:
        time.sleep(1)
        with lock:
            cambio = False
            for s in list(salas.values()):
                if s["estado"] == "activa":
                    rest = s["fin"] - time.time()
                    if rest <= 0:
                        s["estado"] = "finalizada"
                        s["cierra"] = time.time() + RETENCION
                        if s["lider"]:
                            chat_sala(s, "*", f"¡Subasta terminada! Gana {s['lider']} "
                                              f"con ${s['actual']:,.2f}")
                        else:
                            chat_sala(s, "*", "Subasta terminada sin pujas.")
                        difundir_estado(s)
                        cambio = True
                        print(f"[sala {s['id']}] finalizada (ganador: {s['lider']})")
                    else:
                        for c in list(s["miembros"]):
                            enviar(c, {"tipo": "tick", "sala": s["id"], "restante": round(rest)})
                elif s["estado"] in ("finalizada", "cancelada") and not s["miembros"] and time.time() > s["cierra"]:
                    del salas[s["id"]]
                    cambio = True
            if cambio:
                difundir_salas()


# ---------- atención de cada cliente ----------
def atender(conn, addr):
    with lock:
        clientes[conn] = {"nombre": None, "sala": None}
    buf = b""
    try:
        while (datos := conn.recv(4096)):
            buf += datos
            while b"\n" in buf:
                linea, buf = buf.split(b"\n", 1)
                try:
                    m = json.loads(linea.decode())
                except ValueError:
                    continue
                tipo = m.get("tipo")
                if tipo == "nombre":
                    fijar_nombre(conn, m.get("nombre", ""))
                elif clientes[conn]["nombre"] is None:
                    continue                         # sin nombre no se puede hacer nada
                elif tipo == "crear_sala":
                    crear_sala(conn, m)
                elif tipo == "unirse":
                    try:
                        unirse(conn, int(m.get("sala")))
                    except (TypeError, ValueError):
                        pass
                elif tipo == "salir":
                    salir_de_sala(conn)
                elif tipo == "iniciar":
                    iniciar(conn)
                elif tipo == "detener":
                    detener(conn)
                elif tipo == "cancelar_sala":
                    cancelar_sala(conn)
                elif tipo == "puja":
                    pujar(conn, m)
                elif tipo == "chat":
                    chatear(conn, m.get("texto", ""))
                elif tipo == "salas":
                    enviar(conn, {"tipo": "salas", "lista": [resumen(s) for s in salas.values()]})
    except OSError:
        pass                                          # cierre brusco del cliente
    finally:
        with lock:
            salir_de_sala(conn)
            info = clientes.pop(conn, None)
        conn.close()
        if info and info["nombre"]:
            print(f"[-] {info['nombre']} salió | conectados: {conectados()}")


with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((HOST, PORT))
    srv.listen()
    print(f"Servidor de subastas en el puerto {PORT}")
    threading.Thread(target=reloj, daemon=True).start()
    try:
        while True:
            conn, addr = srv.accept()
            threading.Thread(target=atender, args=(conn, addr), daemon=True).start()
    except KeyboardInterrupt:
        print("\nServidor detenido")
