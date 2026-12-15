import os
from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()

uri = os.getenv("NEO4J_URI")
username = os.getenv("NEO4J_USERNAME")
password = os.getenv("NEO4J_PASSWORD")

try:
        driver = GraphDatabase.driver(
                        uri,
                        auth=(username, password)
                        )
        driver.verify_connectivity()
        print("Neo4j authentication successful!")
        with driver.session() as session:
            result = session.run("RETURN 1 AS test")
            print(result.single()["test"])
        driver.close()

except Exception as e:
        print(f"Neo4j connection failed: {type(e).__name__}: {e}")
