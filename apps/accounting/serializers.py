from rest_framework import serializers
from .models import Tax, FinancialYear


class TaxSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tax
        fields = [
            "id",
            "name",
            "tax_type",
            "rate",
            "is_compound",
            "active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_rate(self, value):
        if value < 0:
            raise serializers.ValidationError("Tax rate cannot be negative.")
        if value > 100:
            raise serializers.ValidationError("Tax rate cannot exceed 100%.")
        return value


class FinancialYearSerializer(serializers.ModelSerializer):
    class Meta:
        model = FinancialYear
        fields = [
            "id",
            "name",
            "start_date",
            "end_date",
            "is_current",
            "is_closed",
            "closed_at",
            "closed_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "is_current",
            "is_closed",
            "closed_at",
            "closed_by",
            "created_at",
            "updated_at",
        ]

    def validate(self, data):
        start = data.get("start_date")
        end = data.get("end_date")
        if start and (start.month != 4 or start.day != 1):
            raise serializers.ValidationError(
                {"start_date": "Financial year must start on April 1."}
            )
        if start and end and start >= end:
            raise serializers.ValidationError(
                {"end_date": "end_date must be after start_date."}
            )
        return data
