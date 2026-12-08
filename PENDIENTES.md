# Pendientes — Carrier Transicold / JASS Solutions

Actualizado: 2026-11-12.

## Ya hecho
- Nombre del producto: **JASS Trace**. Renombrado lo visible (títulos, manifest, service worker, API, reportes y correos, logo local en lugar del logo de Carrier alojado en otro repo, nombre de la app Android).
- Secciones por lote (Reefer/Evaporador/Blower/Tanque) en Inspección y Evidencia, y tarea "Video de liberación" (`cea191f`).
- Firma "DESIGNED BY JASS SOLUTIONS" con el logo en el login (`3ee8209`).
- Licencias por serial key (`cda6d75`).

## Por decidir
- [x] Nombre de la app: JASS Trace.
- [ ] Identificador del paquete Android (`com.onrender.carrier_transicold_1.twa`) y dominio del servidor (`carrier-transicold-1.onrender.com`): siguen con el nombre antiguo a propósito. Cambiarlos implica app nueva en Android y actualizar `assetlinks.json`; hacerlo junto con el dominio propio.
- [ ] Colores: se conserva el azul marino actual; falta decidir si el acento pasa al azul del logo (~`#6BA3D0`, ojo con el contraste del texto sobre blanco).
- [ ] Textos de las páginas públicas (`/`, `/nosotros`, `/guia-mantenimiento`) siguen hablando de refrigeración Carrier; reescribirlas con el sitio comercial y revisar el aviso de privacidad con un abogado.

## Por verificar tras el despliegue
- [ ] Lotes: marcar secciones con el botón "Secciones".
- [ ] Celular: chips de sección en la cámara, galería y aviso de secciones sin evidencia al finalizar.
- [ ] Ocultar un lote con respaldo y revisar `Backups_Lotes` (carpetas `Inspección/Reefer`, etc.).
- [ ] Migración en TiDB: columnas `seccion` y `secciones_evidencia` creadas.

## Seguridad y venta
- [ ] Rotar credenciales expuestas: TiDB, `SECRET_KEY` (poner una aleatoria), VAPID, secreto y refresh token de Microsoft, tokens de GitHub.
- [ ] Licencias: definir `LICENSE_REQUIRED` y `LICENSE_PUBLIC_KEY` en cada instalación de cliente.
- [ ] Antes de vender: titularidad del código, licencia de PyMuPDF (AGPL) y uso de la marca Carrier.
- [ ] Material de Carrier que sigue dentro: logo y formato oficial de PDI (`backend/assets`), `alarmas.json` y figuras de manuales, lector de etiquetas Carrier (`series_lector.py`). Quitarlo del núcleo o conseguir autorización escrita.
- [ ] Carpeta de OneDrive: por defecto sigue `carrier-transicold` para no desconectar respaldos existentes. En instalaciones nuevas definir `ONEDRIVE_BASE_FOLDER`.
- [ ] `SECRET_KEY` tiene un valor por defecto inseguro en `auth.py`, `auth_router.py` y `ws.py`: hacer que la app no arranque sin una clave definida.

## Técnico menor
- [ ] Prueba `test_todos_los_routers_quedaron_registrados` falla por la versión de FastAPI de mi entorno (ya fallaba antes de los cambios).
