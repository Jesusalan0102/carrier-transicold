# Guía de instalación

## 1. Requisitos

- Un servidor Linux con **Docker** y **Docker Compose** (2 GB de RAM como mínimo; más si habrá mucho video).
- Para HTTPS: un dominio (por ejemplo `trace.tuempresa.com`) que apunte a la IP del servidor y los puertos 80 y 443
  abiertos. La PWA y la app Android **necesitan HTTPS** para instalarse y para las notificaciones.
- `backend/schema/base.sql` generado (una sola vez, ver más abajo).

## 2. Preparar `base.sql` (una sola vez, en tu equipo)

Las tablas originales del sistema nunca se crearon por código. Genera su estructura desde la base que ya funciona:

```bash
pip install pymysql
python herramientas/exportar_esquema.py --env backend/.env
```

Revisa `backend/schema/base.sql` (solo debe haber nombres de tablas y columnas) y súbelo al repositorio. A partir de ahí,
cualquier instalación nueva crea sus tablas al arrancar. Si la base ya tiene tablas, no se toca nada.

## 3. Instalar

```bash
git clone <repositorio> jass-trace && cd jass-trace
cp .env.example .env
```

Edita `.env`:

| Valor | Cómo obtenerlo |
|---|---|
| `DB_PASSWORD`, `DB_ROOT_PASSWORD` | Inventa dos contraseñas largas y distintas. |
| `SECRET_KEY` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `LICENSE_PUBLIC_KEY` | La imprime `python herramientas/emitir_serial.py init …` (ver [LICENCIAS.md](LICENCIAS.md)). |
| `SETUP_TOKEN` | Opcional. Un código que solo conoce quien instala. |
| `DOMINIO` | Solo si usarás HTTPS automático. |

Arranca:

```bash
docker compose up -d --build                      # solo http://localhost:8000
docker compose --profile https up -d --build      # con dominio y HTTPS automático (Caddy)
docker compose ps                                  # todos deben estar "healthy" / "running"
```

## 4. Primer ingreso

1. Abre `/setup`. Si no definiste `SETUP_TOKEN`, el código está en el registro:
   `docker compose logs app | grep "Código de instalación"`.
2. Captura empresa, administrador y, si hay licencia obligatoria, el serial que emitiste para este cliente.
3. Entra a `/app` con el administrador. Desde ahí crea los usuarios (el plan puede limitar cuántos).
4. Opcional: personaliza la marca en `/app/marca` (si el plan lo incluye).

El asistente deja de existir en cuanto hay un usuario.

## 5. Actualizar

```bash
git pull
docker compose up -d --build
```

Antes de actualizar un cliente real, respalda la base (siguiente sección). Las migraciones de columnas se aplican solas al
arrancar y son idempotentes.

## 6. Respaldar y restaurar la base de datos

```bash
# Respaldo
docker compose exec -T db sh -c 'mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" --single-transaction --databases "$MYSQL_DATABASE"' \
  | gzip > respaldo-$(date +%F).sql.gz

# Restauración (en una base vacía)
gunzip -c respaldo-2026-01-15.sql.gz | docker compose exec -T db sh -c 'mysql -u root -p"$MYSQL_ROOT_PASSWORD"'
```

Prueba una restauración al menos una vez en otro servidor: un respaldo que nunca se restauró no es un respaldo.
La aplicación además puede respaldar a OneDrive cada noche si configuras las variables `MS_*`.

## 7. Contenido opcional de Carrier

Solo si tienes derecho a usarlo: copia el paquete a `./paquetes-privados/carrier/` en el servidor (el compose lo monta de
solo lectura). Sin esa carpeta, PDI y alarmas no aparecen. Nunca lo agregues a git.

## 8. Sin Docker

Python 3.12, una base MySQL 8 o MariaDB 10.6+ y:

```bash
pip install -r backend/requirements.txt
cd backend && JASS_ENFORCE_SECRETS=1 uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers
```

con las variables de `.env.example` exportadas, detrás de nginx/Caddy con HTTPS. Mantén **un solo worker**: los
respaldos y reportes programados corren dentro de la aplicación y se duplicarían. Si tu base exige TLS, `DB_SSL=1`.

## 9. Solución de problemas

| Síntoma | Causa probable |
|---|---|
| `/setup` dice «La base de datos no tiene las tablas del sistema» | Falta `backend/schema/base.sql` (sección 2). Se corrige y se reinicia `app`. |
| La app no arranca: «SECRET_KEY no es segura» | `SECRET_KEY` vacía, corta o de ejemplo. |
| «El servidor no tiene configurada la clave pública de licencias» | Falta `LICENSE_PUBLIC_KEY` (o pon `LICENSE_REQUIRED=0` si no usarás licencias). |
| Error 403 «Módulo no incluido en tu plan» | El serial del cliente no incluye ese módulo; emite uno nuevo con el plan correcto. |
| Error 403 «tu licencia permite hasta N usuarios» | Se alcanzó el tope del plan. |
| No llegan notificaciones push | Faltan `VAPID_PRIVATE_KEY` y `VAPID_PUBLIC_KEY` propias, o no hay HTTPS. |
| No aparecen PDI ni alarmas | No está instalado el paquete opcional de Carrier (es lo esperado). |
