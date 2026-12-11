# Esquema base de la base de datos

Aquí debe estar `base.sql`: la **estructura** (sin datos) de las tablas originales del sistema
(`users`, `unidades`, `asignaciones`, `tickets`, …). Al arrancar contra una base de datos vacía, la aplicación lo
aplica sola. Si la base ya tiene tablas, no hace nada.

`base.sql` no está en el repositorio porque esas tablas siempre se crearon a mano; hay que generarlo UNA vez
desde la base que ya funciona (el script solo lee):

```bash
pip install pymysql
python herramientas/exportar_esquema.py --env backend/.env
git add backend/schema/base.sql && git commit -m "Esquema base"
```

El archivo contiene solo nombres de tablas y columnas. Revísalo antes de subirlo. Sin él, una instalación nueva
muestra en `/setup` el aviso «La base de datos no tiene las tablas del sistema».
