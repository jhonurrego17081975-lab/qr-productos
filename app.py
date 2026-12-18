import json
import os
from functools import wraps

import psycopg
from psycopg.rows import dict_row
import qrcode
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")
QR_FOLDER = os.path.join(BASE_DIR, "static", "qrs")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(QR_FOLDER, exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-key-cambiar")
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["QR_FOLDER"] = QR_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB máximo


def get_db():
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("Falta la variable DATABASE_URL en el entorno.")
    return psycopg.connect(db_url, row_factory=dict_row)


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def generar_qr_png(codigo_id, descripcion, precio, codigo_barras):
    payload_dict = {
        "codigo_id": codigo_id,
        "descripcion": descripcion,
        "precio": float(precio),
        "codigo_barras": codigo_barras,
    }
    payload_json = json.dumps(payload_dict, ensure_ascii=False)

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(payload_json)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    safe_id = secure_filename(codigo_id)
    filename = f"QR_{safe_id}.png"
    filepath = os.path.join(app.config["QR_FOLDER"], filename)
    img.save(filepath)
    return filename, payload_json


def init_db():
    """Crea las tablas si no existen y siembra admin/operador."""
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS usuarios (
                    id SERIAL PRIMARY KEY,
                    codigo_user VARCHAR(50) NOT NULL UNIQUE,
                    rol INTEGER NOT NULL CHECK (rol IN (0, 1)),
                    clave_hash TEXT NOT NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS productos (
                    id SERIAL PRIMARY KEY,
                    codigo_id VARCHAR(60) NOT NULL UNIQUE,
                    imagen TEXT,
                    descripcion TEXT NOT NULL,
                    precio NUMERIC(12, 2) NOT NULL CHECK (precio >= 0),
                    codigo_barras VARCHAR(100) NOT NULL,
                    qr_payload TEXT NOT NULL,
                    creado_por VARCHAR(50) REFERENCES usuarios(codigo_user) ON DELETE SET NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            # Usuarios iniciales con clave hasheada
            usuarios_seed = [
                ("admin", 0, generate_password_hash("admin")),
                ("operador", 1, generate_password_hash("operador")),
            ]
            for user, rol, clave_hash in usuarios_seed:
                cur.execute(
                    """
                    INSERT INTO usuarios (codigo_user, rol, clave_hash)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (codigo_user) DO NOTHING;
                    """,
                    (user, rol, clave_hash),
                )
        conn.commit()
    finally:
        conn.close()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)

    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        if session.get("rol") != 0:
            flash("No tienes permisos para realizar esta acción.", "error")
            return redirect(url_for("dashboard"))
        return f(*args, **kwargs)

    return decorated


@app.route("/", methods=["GET"])
def index():
    if "user" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        codigo_user = request.form.get("codigo_user", "").strip()
        clave = request.form.get("clave", "")

        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT codigo_user, rol, clave_hash FROM usuarios WHERE codigo_user = %s;",
                    (codigo_user,),
                )
                user = cur.fetchone()
        finally:
            conn.close()

        if user and check_password_hash(user["clave_hash"], clave):
            session["user"] = user["codigo_user"]
            session["rol"] = user["rol"]
            return redirect(url_for("dashboard"))

        flash("Usuario o clave incorrectos.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    q = request.args.get("q", "").strip()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            if q:
                like = f"%{q}%"
                cur.execute(
                    """
                    SELECT * FROM productos
                    WHERE codigo_id ILIKE %s OR descripcion ILIKE %s OR codigo_barras ILIKE %s
                    ORDER BY creado_en DESC;
                    """,
                    (like, like, like),
                )
            else:
                cur.execute("SELECT * FROM productos ORDER BY creado_en DESC;")
            productos = cur.fetchall()
    finally:
        conn.close()

    for p in productos:
        p["qr_filename"] = f"QR_{secure_filename(p['codigo_id'])}.png"

    return render_template("dashboard.html", productos=productos, q=q)


@app.route("/productos/crear", methods=["POST"])
@admin_required
def crear_producto():
    codigo_id = request.form.get("codigo_id", "").strip()
    descripcion = request.form.get("descripcion", "").strip()
    precio = request.form.get("precio", "").strip()
    codigo_barras = request.form.get("codigo_barras", "").strip()
    archivo = request.files.get("imagen")

    if not all([codigo_id, descripcion, precio, codigo_barras]):
        flash("Todos los campos obligatorios deben completarse.", "error")
        return redirect(url_for("dashboard"))

    try:
        precio_val = float(precio)
        if precio_val < 0:
            raise ValueError()
    except ValueError:
        flash("El precio debe ser un número válido mayor o igual a 0.", "error")
        return redirect(url_for("dashboard"))

    imagen_filename = None
    if archivo and archivo.filename:
        if not allowed_file(archivo.filename):
            flash("Formato de imagen no permitido (usa PNG, JPG, JPEG o WEBP).", "error")
            return redirect(url_for("dashboard"))
        ext = archivo.filename.rsplit(".", 1)[1].lower()
        imagen_filename = f"{secure_filename(codigo_id)}.{ext}"
        archivo.save(os.path.join(app.config["UPLOAD_FOLDER"], imagen_filename))

    _, payload_json = generar_qr_png(codigo_id, descripcion, precio_val, codigo_barras)

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO productos (codigo_id, imagen, descripcion, precio, codigo_barras, qr_payload, creado_por)
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    codigo_id,
                    imagen_filename,
                    descripcion,
                    precio_val,
                    codigo_barras,
                    payload_json,
                    session["user"],
                ),
            )
        conn.commit()
        flash(f"Producto {codigo_id} y código QR creados correctamente.", "success")
    except psycopg2.IntegrityError:
        conn.rollback()
        flash(f"Ya existe un producto con el código {codigo_id}.", "error")
    finally:
        conn.close()

    return redirect(url_for("dashboard"))


@app.route("/productos/<codigo_id>/eliminar", methods=["POST"])
@admin_required
def eliminar_producto(codigo_id):
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM productos WHERE codigo_id = %s RETURNING imagen;", (codigo_id,))
            deleted = cur.fetchone()
        conn.commit()
        if deleted:
            qr_path = os.path.join(app.config["QR_FOLDER"], f"QR_{secure_filename(codigo_id)}.png")
            if os.path.exists(qr_path):
                os.remove(qr_path)
            if deleted["imagen"]:
                img_path = os.path.join(app.config["UPLOAD_FOLDER"], deleted["imagen"])
                if os.path.exists(img_path):
                    os.remove(img_path)
            flash(f"Producto {codigo_id} eliminado.", "success")
    finally:
        conn.close()
    return redirect(url_for("dashboard"))


@app.route("/qr/<codigo_id>/descargar")
@login_required
def descargar_qr(codigo_id):
    filename = f"QR_{secure_filename(codigo_id)}.png"
    return send_from_directory(app.config["QR_FOLDER"], filename, as_attachment=True)


@app.route("/usuarios", methods=["GET", "POST"])
@admin_required
def usuarios():
    if request.method == "POST":
        codigo_user = request.form.get("codigo_user", "").strip()
        clave = request.form.get("clave", "")
        rol = request.form.get("rol", "1")

        if not codigo_user or not clave or rol not in ("0", "1"):
            flash("Datos de usuario inválidos.", "error")
            return redirect(url_for("usuarios"))

        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO usuarios (codigo_user, rol, clave_hash)
                    VALUES (%s, %s, %s);
                    """,
                    (codigo_user, int(rol), generate_password_hash(clave)),
                )
            conn.commit()
            flash(f"Usuario {codigo_user} creado correctamente.", "success")
        except psycopg2.IntegrityError:
            conn.rollback()
            flash(f"El usuario {codigo_user} ya existe.", "error")
        finally:
            conn.close()

        return redirect(url_for("usuarios"))

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, codigo_user, rol, creado_en FROM usuarios ORDER BY id ASC;")
            lista_usuarios = cur.fetchall()
    finally:
        conn.close()

    return render_template("usuarios.html", usuarios=lista_usuarios)


@app.route("/usuarios/<codigo_user>/eliminar", methods=["POST"])
@admin_required
def eliminar_usuario(codigo_user):
    if codigo_user == session.get("user"):
        flash("No puedes eliminar tu propio usuario en sesión.", "error")
        return redirect(url_for("usuarios"))

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM usuarios WHERE codigo_user = %s;", (codigo_user,))
        conn.commit()
        flash(f"Usuario {codigo_user} eliminado.", "success")
    finally:
        conn.close()

    return redirect(url_for("usuarios"))


if __name__ == "__main__":
    init_db()
    app.run(debug=True)