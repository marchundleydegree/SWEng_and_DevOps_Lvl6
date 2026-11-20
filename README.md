# SWEng_and_DevOps_Lvl6
Level 6 module for Software Engineering and DevOps

## Developer machine setup
Ensure all requirements have been installed by using command 

```
python -m pip install -r requirements.txt
```

from the repository route on your dev system.

## First time database setup for local testing

1. ```
run flask init-db
```

2. Create the schema and seed the demonstration accounts:

   ```
   python -m flask --app app seed-db
   ```
3. Start the server

```
python -m flask --app app run
```
