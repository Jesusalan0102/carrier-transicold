# Licencias: emitir, activar y renovar

> **Recomendado: emite los seriales desde el JASS Master** (proyecto aparte, `jass-master`): un panel web con 2FA que
> administra todos tus productos y clientes, con auditoría, renovaciones y revocación. Genera el formato **v2** (`JL2.…`),
> que lleva el producto, la llave y el plan ya resueltos. **Los seriales v1 (`CTL1.…`) siguen funcionando exactamente igual**
> y esta herramienta (`herramientas/emitir_serial.py`) sigue disponible mientras migras.
>
> Para aceptar seriales v2 no hace falta cambiar nada si ya usas `LICENSE_PUBLIC_KEY`. Si el master rota llaves o maneja
> varias, define además `LICENSE_PUBLIC_KEYS="k1:llave,k2:llave"` (el master te muestra el valor exacto) y, si el
> identificador del producto en el master no es `jass-trace`, `LICENSE_PRODUCT`.

Cada cliente recibe un **serial firmado**. La aplicación solo guarda la llave **pública**, así que puede comprobar un
serial pero nunca fabricarlo.

## Crear tus llaves (una sola vez)

```bash
python herramientas/emitir_serial.py init --salida ~/.jass/licencias.key
```

Imprime `LICENSE_PUBLIC_KEY=…`: esa línea va en el `.env` de **todas** las instalaciones.
La llave privada (`licencias.key`) **no se sube a git ni se instala en servidores de clientes**. Respáldala en dos lugares:
si la pierdes no puedes emitir ni renovar; si se filtra, cualquiera puede fabricar licencias.

Si ya usas un par de llaves, no ejecutes `init`: usa tu llave privada actual con `--clave`.

## Emitir un serial

```bash
python herramientas/emitir_serial.py emitir --clave ~/.jass/licencias.key \
    --cliente "Taller Ejemplo" --plan profesional --usuarios 30 --dias 365
```

| Opción | Efecto |
|---|---|
| `--plan` | `esencial`, `profesional` o `empresarial` (ver tabla). |
| `--usuarios N` | Máximo de usuarios. `0` u omitido = sin límite. |
| `--modulos a,b,c` | Lista exacta de módulos; **anula** al plan. |
| `--dias N` | Vigencia. `0` = indefinida. Por defecto 365. |
| `--instalacion ID` | Liga el serial a **una** instalación (el «ID de instalación» que se ve en `/setup` y `/activar`). Evita que se copie a otro servidor. |

Para revisar un serial: `python herramientas/emitir_serial.py ver SERIAL --publica LLAVE_PUBLICA`.

## Planes y módulos

| Módulo | Esencial | Profesional | Empresarial |
|---|:-:|:-:|:-:|
| Núcleo (operaciones, unidades, lotes, evidencias en foto, reportes, usuarios) | ✔ | ✔ | ✔ |
| `video` | ✔ | ✔ | ✔ |
| `asistencia` | — | ✔ | ✔ |
| `inventario` | — | ✔ | ✔ |
| `tickets` | — | ✔ | ✔ |
| `schedule` | — | ✔ | ✔ |
| `marca` (nombre y logo) | — | ✔ | ✔ |
| `marca_completa` (colores, sin «Powered by») | — | — | ✔ |

Un serial **sin plan ni módulos** (los emitidos antes de esta versión) no restringe nada: sigue funcionando igual.
Un módulo fuera del plan responde 403 y su pantalla muestra «Módulo no incluido».

> Pendiente de implementar: el límite de capacidad de video del plan Esencial. Hoy el video está disponible en los tres planes
> sin tope.

## Activar en el cliente

- **Instalación nueva:** el serial se pega en `/setup`.
- **Instalación en marcha, o renovación:** se pega en `/activar`. La nueva licencia reemplaza a la anterior. La pantalla no pide sesión (tiene que funcionar también cuando la licencia venció), pero solo acepta seriales con firma válida.

Con `LICENSE_REQUIRED=1`, al vencer hay `LICENSE_GRACE_DAYS` días de gracia con aviso y luego se bloquea el acceso.
La pantalla `/activar` sigue disponible para renovar.

## Revocar

Agrega el id de la licencia (se imprime al emitirla) a `LICENSE_REVOKED_IDS` (separados por comas) en el `.env` del cliente
y reinicia `app`.

## Llevar un cliente a otro plan

Emite un serial nuevo con el plan o los módulos nuevos y actívalo en `/activar`. Si el nuevo plan tiene menos usuarios que los ya creados, no se
borra nada: simplemente no se podrán crear más hasta quedar por debajo del tope.
