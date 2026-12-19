from app import db


def demo_db():
    """Свежая БД в памяти с демо-данными из задания (через те же адаптеры API, что и приложение)."""
    return db.open_database(":memory:")


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
