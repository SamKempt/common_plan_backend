from rest_framework import serializers


ALLOWED_SERVICE_KEYS = {"pcp", "specialist", "generic_rx", "urgent_care", "er"}


def _validate_service_keys(value):
    unknown = sorted(set(value) - ALLOWED_SERVICE_KEYS)
    if unknown:
        raise serializers.ValidationError(
            f"Unknown service key(s): {', '.join(unknown)}. "
            f"Allowed keys: {', '.join(sorted(ALLOWED_SERVICE_KEYS))}."
        )
    return value


class PersonSerializer(serializers.Serializer):
    age = serializers.IntegerField(min_value=0)
    is_pregnant = serializers.BooleanField(required=False, default=False)
    is_parent = serializers.BooleanField(required=False, default=False)
    uses_tobacco = serializers.BooleanField(required=False, default=False)
    gender = serializers.CharField()


class StructuredPlansRequestSerializer(serializers.Serializer):
    zip_code = serializers.CharField()
    year = serializers.IntegerField()
    income = serializers.IntegerField()

    # Optional[List[Dict[str, Any]]]
    people = PersonSerializer(many=True, required=False, allow_null=True, default=None)

    sort = serializers.CharField(required=False, default="premium")
    order = serializers.ChoiceField(
        choices=["asc", "desc"], required=False, default="asc"
    )
    filters = serializers.DictField(required=False, allow_null=True, default=None)
    offset = serializers.IntegerField(required=False, default=0)


class SimulateBatchRequestSerializer(serializers.Serializer):
    request_id = serializers.CharField(
        help_text="request_id returned by /api/plans/structured"
    )

    usage = serializers.DictField(
        child=serializers.IntegerField(min_value=0),
        validators=[_validate_service_keys],
        help_text="Annual utilization counts per service key (pcp, specialist, er, urgent_care, generic_rx, ...).",
    )

    allowed_amounts = serializers.DictField(
        child=serializers.FloatField(min_value=0),
        required=False,
        allow_null=True,
        default=None,
        validators=[_validate_service_keys],
        help_text="Optional overrides to allowed amounts per service key.",
    )

    tier = serializers.ChoiceField(
        choices=["in_network", "out_of_network"], required=False, default="in_network"
    )
    premium_basis = serializers.ChoiceField(
        choices=["net", "gross"], required=False, default="net"
    )
    include_premiums = serializers.BooleanField(required=False, default=True)

    # Optional: return full breakdown per plan (bigger payload)
    include_details = serializers.BooleanField(required=False, default=False)
