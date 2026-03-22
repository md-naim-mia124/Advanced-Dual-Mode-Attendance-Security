import pandas as pd
import sqlite3
import os

# --- Define your database file name here ---
db_file_name = 'data/faces_registry.db'
# ------------------------------------------

# Connect to the SQLite database
try:
    conn = sqlite3.connect(db_file_name)
    
    # Find all table names in the database
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = cursor.fetchall()

    if not tables:
        print(f"No tables found in '{db_file_name}'.")
    else:
        print(f"Found {len(tables)} tables. Starting conversion...")

        # Iterate over each table and save it as a separate CSV file
        for table_info in tables:
            table_name = table_info[0]
            output_csv_name = f"{table_name}.csv"
            
            try:
                # Use pandas to read the SQL table directly into a DataFrame
                df = pd.read_sql_query(f"SELECT * FROM {table_name}", conn)
                
                # Save the DataFrame to a CSV file
                # index=False prevents pandas from writing the row index (0, 1, 2...)
                df.to_csv(output_csv_name, index=False, encoding='utf-8')
                print(f"✅ Success: Table '{table_name}' saved as '{output_csv_name}'")
                
            except Exception as e:
                print(f"❌ Failed: Could not convert table '{table_name}'. Error: {e}")

except sqlite3.Error as e:
    print(f"❌ Failed to connect to the database. Error: {e}")
    if not os.path.exists(db_file_name):
        print(f"Note: Please check if '{db_file_name}' exists in this folder.")
finally:
    # Close the database connection
    if 'conn' in locals() and conn:
        conn.close()

print("\nConversion process finished.")