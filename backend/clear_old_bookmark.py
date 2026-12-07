import os
import sqlite3

# Adjust path if segments.db is inside backend/ or data/
db_path = "C:\\Users\\shivu\\Desktop\\extension\\backend\\database\\segments.db"

if not os.path.exists(db_path):
    print(f"❌ Could not find '{db_path}'. Make sure the script is in the same directory.")
else:
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Find all user-created table names in the database
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table';"
        )

        tables = [
            row[0]
            for row in cursor.fetchall()
            if not row[0].startswith("sqlite_")
        ]

        if not tables:
            print("ℹ️ No tables found in database.")
        else:
            for table in tables:
                cursor.execute(f"DELETE FROM {table};")
                print(f"🧹 Cleared all records from table: '{table}'")

            conn.commit()

            # Reclaim unused disk space
            cursor.execute("VACUUM;")

            print("✅ Database reset complete. Ready for new bookmarks!")

    except sqlite3.Error as e:
        print(f"❌ SQLite error: {e}")

    finally:
        if 'conn' in locals():
            conn.close()