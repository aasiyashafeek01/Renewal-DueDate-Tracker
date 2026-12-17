
from getpass import getpass

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.password_validation import validate_password


class Command(BaseCommand):
    help = 'Create the initial application Super User.'

    def handle(self, *args, **options):
        User = get_user_model()

        if User.objects.filter(is_application_superuser=True).exists():
            raise CommandError(
                'An application Super User already exists.'
            )

        username = input('Username: ').strip()
        email = input('Email: ').strip().lower()

        if not username or not email:
            raise CommandError('Username and email are required.')

        password = getpass('Password: ')
        confirm_password = getpass('Confirm password: ')

        if password != confirm_password:
            raise CommandError('Passwords do not match.')

        user = User(
            username=username,
            email=email,
            is_application_superuser=True,
        )

        try:
            validate_password(password, user=user)
        except Exception as error:
            raise CommandError(str(error))

        User.objects.create_superuser(
            username=username,
            email=email,
            password=password,
            is_application_superuser=True,
        )

        self.stdout.write(
            self.style.SUCCESS(
                'Application Super User created successfully.'
            )
        )
