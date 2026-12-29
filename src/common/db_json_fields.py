import json

PENDING_PUBLICATION = "publication_pending"
DELIVERY_COMMAND_ID = "delivery_command_id"


class DBJsonFieldEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, DBJsonField):
            return obj.__dict__
        return json.JSONEncoder.default(self, obj)

    @staticmethod
    def json_dumper(obj):
        return json.dumps(obj, cls=DBJsonFieldEncoder)


class DBJsonField:
    pass
