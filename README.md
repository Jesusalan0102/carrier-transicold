# JASS Trace

Plataforma web y móvil (PWA / Android) para coordinar y dar **trazabilidad a las operaciones de equipos técnicos en
campo y taller**: asignación de actividades, unidades y lotes, evidencias en foto y video, asistencia con GPS,
inventario, tickets y reportes. Se vende por **licencia anual por instalación**: cada cliente tiene su propio
despliegue, su propia base de datos y un serial firmado que define su plan.

> Producto de **JASS Solutions**. Este repositorio es privado: contiene código propietario.

## Qué incluye

| Área | Módulo de licencia |
|---|---|
| Operaciones, actividades y asignación a técnicos, unidades, lotes, evidencias en foto, reportes (Excel y correo), usuarios y roles, notificaciones push, respaldos a OneDrive | núcleo (siempre) |
| Evidencias en video por partes y reanudables | `video` |
| Asistencia con validación por GPS y horarios | `asistencia` |
| Inventario | `inventario` |
| Tickets y solicitudes | `tickets` |
| Programación de producción | `schedule` |
| Nombre y logo propios | `marca` |
| Colores propios y sin «Powered by JASS Trace» | `marca_completa` |

Los planes (Esencial, Profesional, Empresarial) agrupan estos módulos: ver [docs/LICENCIAS.md](docs/LICENCIAS.md).

## Instalar un cliente nuevo (Docker)

Requisitos: un servidor con Docker y Docker Compose.

```bash
git clone <este-repositorio> jass-trace && cd jass-trace
cp .env.example .env            # edita los valores OBLIGATORIOS (contraseñas, SECRET_KEY, llave pública de licencias)
docker compose up -d --build
docker compose logs app | grep "Código de instalación"      # si no definiste SETUP_TOKEN
```

Abre `http://localhost:8000/setup` (o tu dominio) y completa el asistente: empresa, administrador y, si la licencia es
obligatoria, el serial de activación. Con dominio y HTTPS automático:
`docker compose --profile https up -d --build` (define `DOMINIO` en `.env`).

**Antes de la primera instalación limpia** hay que generar una vez `backend/schema/base.sql` desde tu base actual:
ver [backend/schema/LEEME.md](backend/schema/LEEME.md). Guía completa, actualizaciones y respaldos:
[docs/INSTALACION.md](docs/INSTALACION.md).

## Vender y activar licencias

```bash
python herramientas/emitir_serial.py init --salida ~/.jass/licencias.key           # una sola vez; guarda la llave privada
python herramientas/emitir_serial.py emitir --clave ~/.jass/licencias.key \
    --cliente "Taller Ejemplo" --plan profesional --usuarios 30 --dias 365
```

El cliente pega el serial en `/setup` (o en `/activar` más adelante). Detalles, renovaciones y revocación:
[docs/LICENCIAS.md](docs/LICENCIAS.md). **Respalda la llave privada**: sin ella no puedes emitir ni renovar licencias.

## Marca del cliente

Con un plan que la incluya, el administrador cambia nombre, logo y colores en `/app/marca`. Se aplica a la aplicación,
al manifiesto de la PWA y a las páginas públicas. Sin personalizar, se ve «JASS Trace».

## Contenido de Carrier (opcional)

Los módulos *PDI pre-entrega* y *Alarm troubleshooting* usan material de Carrier que **no forma parte del producto**.
Si tienes derecho a usarlo, colócalo en `backend/paquetes/carrier/` (o en la carpeta de `PAQUETE_CARRIER_DIR`) y se
activa solo; sin él, esos módulos no aparecen. Ver [backend/paquetes/carrier/LEEME.md](backend/paquetes/carrier/LEEME.md).
La carpeta está en `.gitignore` y en `.dockerignore`: no se versiona ni se incluye en la imagen.

## Configuración

Todo se define con variables de entorno (en Docker, en `.env`). Las principales:

| Variable | Para qué |
|---|---|
| `DB_PASSWORD`, `DB_ROOT_PASSWORD` | Contraseñas de la base de datos (Docker). |
| `SECRET_KEY` | Firma de sesiones. Mínimo 32 caracteres aleatorios; con Docker la app no arranca sin una válida. |
| `SETUP_TOKEN` | Código que pide `/setup`. Si falta, se genera uno y se imprime en el registro. |
| `LICENSE_REQUIRED`, `LICENSE_PUBLIC_KEY` | Exigir serial de activación y llave pública con la que se verifican. |
| `LICENSE_GRACE_DAYS`, `LICENSE_REVOKED_IDS` | Días de gracia tras vencer; ids de licencias revocadas. |
| `LICENSE_PUBLIC_KEYS`, `LICENSE_PRODUCT` | Llaves públicas (`kid:llave,…`) y nombre del producto, para seriales v2 del JASS Master. |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_SSL` | Conexión a la base (sin Docker). `DB_SSL=1` para bases que exigen TLS. |
| `APP_BASE_URL` | URL pública para armar enlaces en correos y avisos. |
| `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_EMAIL` | Notificaciones push. Sin llaves propias, quedan desactivadas en Docker. |
| `MS_CLIENT_ID_PERSONAL`, `MS_CLIENT_SECRET_PERSONAL`, `MS_REFRESH_TOKEN`, `ONEDRIVE_BASE_FOLDER` | Respaldos y reportes con OneDrive. |
| `REPORTE_SEMANAL_HABILITADO`, `REPORTE_SEMANAL_DESTINATARIOS`, `RESPALDO_HORA` | Reporte semanal y hora del respaldo nocturno. |
| `SENTRY_DSN` | Monitoreo de errores (opcional). |
| `PAQUETE_CARRIER_DIR` | Carpeta con el contenido opcional de Carrier. |

Plantilla comentada: [.env.example](.env.example). Otras variables menores están documentadas en el código.

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend && python -m pytest -q                  # pruebas unitarias (no necesitan base de datos)
```

Pruebas de integración con una base MySQL/MariaDB real y vacía (crean y borran tablas):
`JASS_TEST_DB=1 DB_HOST=127.0.0.1 DB_PORT=3306 DB_USER=… DB_PASSWORD=… DB_NAME=… python -m pytest tests/test_integracion_bd.py`.

## Estructura

```
backend/            aplicación FastAPI (main.py, routers/, static/, tests/)
  marca.py          marca configurable            licencia.py        planes, módulos y límites
  setup_inicial.py  asistente /setup              esquema.py         crea las tablas en una BD nueva
  paquetes.py       contenido opcional de Carrier arranque.py        comprobaciones de seguridad al iniciar
herramientas/       emitir_serial.py, exportar_esquema.py (no van en la imagen)
twa/                app Android (Trusted Web Activity)
Dockerfile, docker-compose.yml, Caddyfile, .env.example
docs/               INSTALACION.md, LICENCIAS.md
```

## Seguridad: lo que ya está y lo que falta

Ya: contraseñas con bcrypt, SQL parametrizado, `SECRET_KEY` obligatoria en Docker, código de instalación y límite de
intentos en `/setup`, llaves de push propias por instalación, licencias firmadas con Ed25519.
Pendiente (ver `PENDIENTES.md`): límite de intentos en el login, CORS restringido, cabeceras de seguridad,
recuperación de contraseña y segundo factor, migraciones versionadas.
