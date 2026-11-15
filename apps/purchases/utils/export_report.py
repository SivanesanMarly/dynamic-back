import csv
from django.http import HttpResponse
from openpyxl import Workbook

def export_to_csv(filename, fieldnames, data):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.DictWriter(response, fieldnames=fieldnames)
    writer.writeheader()
    for row in data:
        writer.writerow(row)
    return response

def export_to_excel(filename, data, sheet_name="Sheet1"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    if not data:
        data = []

    # Write header
    headers = list(data[0].keys()) if data else []
    ws.append(headers)

    # Write rows
    for row in data:
        ws.append([row.get(col) for col in headers])

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response
