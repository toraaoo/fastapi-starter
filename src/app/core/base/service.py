from abc import ABC

from .app import AppObject


class Service(AppObject, ABC):
    """
    Base class for services: a feature's business logic.

    Routes call services; services call repositories. Declare collaborators as
    ``__init__`` parameters so FastAPI injects them:

        class UserService(Service):
            def __init__(self, users: Annotated[UserRepository, Depends()]):
                self.users = users
    """

    pass
