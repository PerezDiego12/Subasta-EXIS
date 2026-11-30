import socket, threading, json, sys
import tkinter as tk
from tkinter import ttk, simpledialog, messagebox

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"

root = tk.Tk()
root.title("Subastas Unitrópico")

st = {"nombre": None, "sala": None, "estado": None}   # estado local del cliente

ESTADOS = {"espera": "En espera", "activa": "En curso",
           "finalizada": "Finalizada", "cancelada": "Detenida"}
ROLES = {"vendedor": "Vendedor",
         "participante": "Participante (puedes pujar)",
         "espectador": "Espectador (solo mirar)"}

# --- Conexión ---
s = socket.socket()
try:
    s.connect((HOST, 8000))
except OSError:
    messagebox.showerror("Error", f"No se pudo conectar a {HOST}:8000")
    sys.exit()


def enviar(msg):
    try:
        s.sendall((json.dumps(msg) + "\n").encode())
    except OSError:
        pass


def fmt_tiempo(seg):
    return f"{seg // 60:02d}:{seg % 60:02d}"


# =====================================================================
#  PANTALLA 1: LOBBY (lista de salas)
# =====================================================================
f_lobby = tk.Frame(root)
tk.Label(f_lobby, text="Salas de subasta", font=("Arial", 14, "bold")).pack(anchor="w", padx=8, pady=(8, 0))

cols = [("item", "Item", 170), ("vendedor", "Vendedor", 90), ("estado", "Estado", 85),
        ("precio", "Precio", 90), ("personas", "Personas", 65), ("rol", "Entras como", 100)]
tabla = ttk.Treeview(f_lobby, columns=[c[0] for c in cols], show="headings",
                     height=10, selectmode="browse")
for cid, titulo, ancho in cols:
    tabla.heading(cid, text=titulo)
    tabla.column(cid, width=ancho, anchor="w")
tabla.pack(padx=8, pady=8)

fila_l = tk.Frame(f_lobby)
fila_l.pack(pady=(0, 8))


def entrar_sala():
    sel = tabla.selection()
    if not sel:
        return messagebox.showinfo("Salas", "Selecciona una sala de la lista.")
    enviar({"tipo": "unirse", "sala": int(sel[0])})


def aplicar_salas(lista):
    sel = tabla.selection()
    tabla.delete(*tabla.get_children())
    for sa in lista:
        if sa["vendedor"] == st["nombre"]:
            rol = "Vendedor"
        else:
            rol = "Participante" if sa["estado"] == "espera" else "Espectador"
        precio = sa["actual"] if sa["lider"] else sa["inicial"]
        tabla.insert("", "end", iid=str(sa["id"]),
                     values=(sa["item"], sa["vendedor"], ESTADOS[sa["estado"]],
                             f"${precio:,.2f}", sa["personas"], rol))
    if sel and tabla.exists(sel[0]):
        tabla.selection_set(sel[0])


def nueva_sala():
    win = tk.Toplevel(root)
    win.title("Crear sala")
    campos = {}
    for i, (etq, defecto) in enumerate([("Item", ""), ("Descripción", ""),
                                        ("Precio inicial", "10"), ("Duración (s)", "60")]):
        tk.Label(win, text=etq).grid(row=i, column=0, sticky="e", padx=6, pady=4)
        e = tk.Entry(win, width=30)
        e.insert(0, defecto)
        e.grid(row=i, column=1, padx=6, pady=4)
        campos[etq] = e

    def crear():
        try:
            enviar({"tipo": "crear_sala",
                    "item": campos["Item"].get(),
                    "desc": campos["Descripción"].get(),
                    "precio": float(campos["Precio inicial"].get().replace(",", ".")),
                    "segundos": int(campos["Duración (s)"].get())})
            win.destroy()
        except ValueError:
            messagebox.showwarning("Sala", "Precio y duración deben ser números.", parent=win)

    tk.Button(win, text="Crear", command=crear).grid(row=4, column=0, columnspan=2, pady=8)


tk.Button(fila_l, text="Entrar / Espectar", command=entrar_sala).pack(side="left", padx=4)
tk.Button(fila_l, text="Crear sala", command=nueva_sala).pack(side="left", padx=4)
tk.Button(fila_l, text="Actualizar", command=lambda: enviar({"tipo": "salas"})).pack(side="left", padx=4)
tabla.bind("<Double-1>", lambda e: entrar_sala())

# =====================================================================
#  PANTALLA 2: SALA
# =====================================================================
f_sala = tk.Frame(root)

izq = tk.Frame(f_sala)
izq.grid(row=0, column=0, padx=8, pady=8, sticky="n")

lbl_item = tk.Label(izq, text="", font=("Arial", 14, "bold"))
lbl_item.pack(anchor="w")
lbl_desc = tk.Label(izq, text="", wraplength=290, justify="left")
lbl_desc.pack(anchor="w")
lbl_rol = tk.Label(izq, text="", fg="#1f4fb5")
lbl_rol.pack(anchor="w", pady=(4, 0))
lbl_precio = tk.Label(izq, text="", font=("Arial", 18, "bold"), fg="#1a7f37")
lbl_precio.pack(anchor="w", pady=(6, 0))
lbl_lider = tk.Label(izq, text="")
lbl_lider.pack(anchor="w")
lbl_tiempo = tk.Label(izq, text="", font=("Arial", 14), fg="#b00020", wraplength=290, justify="left")
lbl_tiempo.pack(anchor="w", pady=(4, 6))

tk.Label(izq, text="Pujas:").pack(anchor="w")
pujas_txt = tk.Text(izq, width=38, height=7, state="disabled")
pujas_txt.pack()

fila = tk.Frame(izq)
fila.pack(pady=6, anchor="w")
caja_puja = tk.Entry(fila, width=14)
caja_puja.pack(side="left")
btn_pujar = tk.Button(fila, text="Pujar", state="disabled")
btn_pujar.pack(side="left", padx=6)

fila_b = tk.Frame(izq)
fila_b.pack(anchor="w")
btn_iniciar = tk.Button(fila_b, text="Iniciar subasta", state="disabled",
                        command=lambda: enviar({"tipo": "iniciar"}))
btn_iniciar.pack(side="left", padx=(0, 6))
btn_salir = tk.Button(fila_b, text="Salir de la sala")
btn_salir.pack(side="left")

# Controles de emergencia: solo se muestran al vendedor
fila_c = tk.Frame(izq)
btn_detener = tk.Button(fila_c, text="Detener subasta", fg="#b00020")
btn_detener.pack(side="left", padx=(0, 6))
btn_cancelar = tk.Button(fila_c, text="Cancelar sala", fg="#b00020")
btn_cancelar.pack(side="left")


def detener():
    if messagebox.askyesno("Detener subasta",
                           "¿Detener la subasta en curso?\nNo habrá ganador."):
        enviar({"tipo": "detener"})


def cancelar_sala():
    if messagebox.askyesno("Cancelar sala",
                           "¿Cancelar la sala?\nTodos serán devueltos al lobby."):
        enviar({"tipo": "cancelar_sala"})


btn_detener["command"] = detener
btn_cancelar["command"] = cancelar_sala

tk.Label(izq, text="En la sala:").pack(anchor="w", pady=(8, 0))
lbl_asist = tk.Label(izq, text="", wraplength=290, justify="left", fg="#444")
lbl_asist.pack(anchor="w")

der = tk.Frame(f_sala)
der.grid(row=0, column=1, padx=8, pady=8, sticky="n")
tk.Label(der, text="Chat de la sala:").pack(anchor="w")
historial = tk.Text(der, width=38, height=20, state="disabled")
historial.pack()
fila2 = tk.Frame(der)
fila2.pack(pady=8, anchor="w")
caja = tk.Entry(fila2, width=30)
caja.pack(side="left")


def escribir(widget, texto):
    widget["state"] = "normal"
    widget.insert("end", texto + "\n")
    widget["state"] = "disabled"
    widget.see("end")


def limpiar(widget):
    widget["state"] = "normal"
    widget.delete("1.0", "end")
    widget["state"] = "disabled"


def mostrar(texto):
    escribir(historial, texto)


def enviar_chat():
    texto = caja.get().strip()
    if texto:
        enviar({"tipo": "chat", "texto": texto})
        caja.delete(0, "end")


tk.Button(fila2, text="Enviar", command=enviar_chat).pack(side="left", padx=6)
caja.bind("<Return>", lambda e: enviar_chat())


def pujar():
    try:
        monto = float(caja_puja.get().replace(",", "."))
    except ValueError:
        return messagebox.showwarning("Puja", "Escribe un número válido.")
    enviar({"tipo": "puja", "monto": monto})
    caja_puja.delete(0, "end")


btn_pujar["command"] = pujar
caja_puja.bind("<Return>", lambda e: pujar())


# --- cambio de pantalla ---
def mostrar_lobby():
    f_sala.pack_forget()
    f_lobby.pack()
    st["sala"] = None
    st["estado"] = None
    root.title(f"Subastas Unitrópico - {st['nombre']}")


def mostrar_sala():
    f_lobby.pack_forget()
    f_sala.pack()


def salir_sala():
    enviar({"tipo": "salir"})
    mostrar_lobby()


btn_salir["command"] = salir_sala


def aplicar_estado(sub, rol):
    st["estado"] = sub["estado"]
    root.title(f"Subastas Unitrópico - {st['nombre']} - {sub['item']}")
    lbl_item["text"] = sub["item"]
    lbl_desc["text"] = f"{sub['desc']}\nVendedor: {sub['vendedor']}".strip()
    lbl_rol["text"] = "Tu rol: " + ROLES[rol]

    if sub["lider"]:
        lbl_precio["text"] = f"${sub['actual']:,.2f}"
        lbl_lider["text"] = f"Líder: {sub['lider']}"
    else:
        lbl_precio["text"] = f"${sub['inicial']:,.2f}"
        lbl_lider["text"] = "Precio inicial · sin pujas"

    lbl_asist["text"] = ", ".join(f"{n} ({r})" for n, r in sub["asistentes"])

    pujas_txt["state"] = "normal"
    pujas_txt.delete("1.0", "end")
    pujas_txt.insert("end", "".join(f"{h}  {n}: ${m:,.2f}\n" for n, m, h in sub["pujas"]))
    pujas_txt["state"] = "disabled"
    pujas_txt.see("end")

    if sub["estado"] == "espera":
        lbl_tiempo["text"] = f"Aún no empieza · dura {fmt_tiempo(sub['duracion'])}"
        lbl_tiempo["fg"] = "#8a6d00"
    elif sub["estado"] == "activa":
        lbl_tiempo["text"] = "⏱ " + fmt_tiempo(sub["restante"])
        lbl_tiempo["fg"] = "#b00020"
    elif sub["estado"] == "cancelada":
        lbl_tiempo["text"] = "DETENIDA por el vendedor · sin ganador"
        lbl_tiempo["fg"] = "#555555"
    else:
        ganador = f"Ganó {sub['lider']}" if sub["lider"] else "Sin ganador"
        lbl_tiempo["text"] = f"FINALIZADA · {ganador}"
        lbl_tiempo["fg"] = "#555555"

    puede_pujar = rol == "participante" and sub["estado"] == "activa"
    btn_pujar["state"] = "normal" if puede_pujar else "disabled"
    btn_iniciar["state"] = "normal" if (rol == "vendedor" and sub["estado"] == "espera") else "disabled"

    # Controles de emergencia: visibles únicamente para el vendedor
    if rol == "vendedor":
        fila_c.pack(after=fila_b, anchor="w", pady=(6, 0))
        btn_detener["state"] = "normal" if sub["estado"] == "activa" else "disabled"
    else:
        fila_c.pack_forget()


# =====================================================================
#  Mensajes del servidor (se ejecutan en el hilo de la ventana)
# =====================================================================
def pedir_nombre(aviso="¿Cómo te llamas?"):
    n = simpledialog.askstring("Nombre de usuario", aviso, parent=root)
    if not n or not n.strip():
        root.destroy()
        return
    st["nombre"] = n.strip()
    enviar({"tipo": "nombre", "nombre": st["nombre"]})


def procesar(m):
    t = m.get("tipo")
    if t == "error_nombre":
        pedir_nombre(m["texto"])
    elif t == "ok_nombre":
        st["nombre"] = m["nombre"]
        mostrar_lobby()
    elif t == "salas":
        aplicar_salas(m["lista"])
    elif t == "entrar":
        st["sala"] = m["sala"]
        limpiar(historial)
        limpiar(pujas_txt)
        mostrar_sala()
    elif t == "estado":
        if m["sala"]["id"] == st["sala"]:
            aplicar_estado(m["sala"], m["rol"])
    elif t == "tick":
        if m["sala"] == st["sala"] and st["estado"] == "activa":
            lbl_tiempo["text"] = "⏱ " + fmt_tiempo(m["restante"])
    elif t == "chat":
        if m["sala"] == st["sala"]:
            mostrar(f"* {m['texto']}" if m["de"] == "*" else f"{m['de']}: {m['texto']}")
    elif t == "sala_cerrada":
        mostrar_lobby()
        messagebox.showinfo("Sala cerrada", m["texto"])
    elif t == "error":
        if st["sala"] is None:
            messagebox.showwarning("Aviso", m["texto"])
        else:
            mostrar(f"! {m['texto']}")


def recibir():
    buf = b""
    while True:
        try:
            datos = s.recv(4096)
        except OSError:
            break
        if not datos:
            break
        buf += datos
        while b"\n" in buf:
            linea, buf = buf.split(b"\n", 1)
            try:
                msg = json.loads(linea.decode())
            except ValueError:
                continue
            root.after(0, procesar, msg)
    root.after(0, lambda: messagebox.showerror("Desconectado", "Se perdió la conexión con el servidor."))


threading.Thread(target=recibir, daemon=True).start()
pedir_nombre()
root.mainloop()
s.close()
