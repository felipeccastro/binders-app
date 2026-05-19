import datetime

from peewee import (
    AutoField,
    BooleanField,
    CharField,
    DateTimeField,
    ForeignKeyField,
    Model,
    SqliteDatabase,
    TextField,
)

db = SqliteDatabase("scalar.db")


class BaseModel(Model):
    class Meta:
        database = db


class User(BaseModel):
    id = AutoField()
    email = CharField(unique=True)
    name = CharField()
    password = CharField()
    created_at = DateTimeField(default=datetime.datetime.now)


class Task(BaseModel):
    id = AutoField()
    title = CharField()
    description = TextField(default="")
    status = CharField(default="todo")  # todo | doing | done
    assignee = ForeignKeyField(User, null=True, backref="assigned_tasks")
    created_by = ForeignKeyField(User, backref="created_tasks")
    created_at = DateTimeField(default=datetime.datetime.now)
    updated_at = DateTimeField(default=datetime.datetime.now)


class Invite(BaseModel):
    id = AutoField()
    email = CharField()
    token = CharField(unique=True)
    invited_by = ForeignKeyField(User, backref="sent_invites")
    accepted = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)


def init_db() -> None:
    with db:
        db.create_tables([User, Task, Invite], safe=True)
