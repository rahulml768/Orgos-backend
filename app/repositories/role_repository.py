from app.db.base_repository import BaseRepository


class RoleRepository(BaseRepository):

    def __init__(self):
        super().__init__("roles")

    def get_by_name(self, name: str):
        return self.find_one(name=name)
