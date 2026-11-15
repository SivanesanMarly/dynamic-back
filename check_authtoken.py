from django.db import connection
cursor = connection.cursor()
cursor.execute("SHOW TABLES LIKE 'authtoken_token'")
result = cursor.fetchall()
print("authtoken_token table exists:", bool(result), result)

cursor.execute("SHOW TABLES LIKE 'authtoken%'")
print("authtoken tables:", cursor.fetchall())
