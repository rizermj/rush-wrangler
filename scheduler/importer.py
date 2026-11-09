import math
import pandas as pd
from models import Recruiter
from models import Round
from models import Party

def load_recruiters(filename):
    df = pd.read_csv(filename)
    
    recruiters = []
    for _, row in df.iterrows():

        recruiter = Recruiter(
            username=row["username"],
            name=row["name"],
            year=row["year"],
            unavailable_parties=set()
        )

        recruiters.append(recruiter)

    lookup = {
        recruiter.username: recruiter
        for recruiter in recruiters
    }

    return recruiters, lookup

def load_rounds(filename):

    df = pd.read_csv(filename)

    rounds = []

    for _, row in df.iterrows():

        name = row["Round Name"]
        bump_group_size = row["Bump Group Size"]
        num_parties = row["Number of Parties"]

        current_round = Round(
            name=name,
            bump_group_size=bump_group_size,
            num = num_parties
        )

        for i in range(1, num_parties + 1):

            # "Party {i}" is the number of PNMs attending, NOT the number
            # of recruiters needed. Every PNM needs to talk to a full bump
            # group, so round up to the next multiple of the group size --
            # e.g. 62 PNMs with a group size of 3 needs 21 groups (63
            # recruiters), not 62.
            pnm_count = row[f"Party {i}"]
            num_groups = math.ceil(pnm_count / bump_group_size)
            recruiters_needed = int(num_groups * bump_group_size)

            party = Party(
                round_name=name,
                party_num=i,
                recruiters_needed=recruiters_needed,
                group_size=bump_group_size,
                pnm_count=int(pnm_count),
            )

            current_round.parties.append(party)

        rounds.append(current_round)
       

    return rounds

def build_party_lookup(rounds):

    lookup = {}

    for round in rounds:
        for party in round.parties:
            lookup[(round.name, party.party_num)] = party

    return lookup

def load_availability(filename, round_name, recruiter_lookup, party_lookup):

    df = pd.read_csv(filename)

    for _, row in df.iterrows():

        recruiter = recruiter_lookup[row["username"]]

        for i in range(1, len(df.columns)):

            if row[f"party_{i}"] == 0:

                party = party_lookup[(round_name, i)]

                recruiter.unavailable_parties.add(party)

def load_preferences(filename, lookup):
    
    df = pd.read_csv(filename)

    for _, row in df.iterrows():

        recruiter = lookup[row["username"]]
       
        for column in ["preference_1", "preference_2", "preference_3"]:
            
            preference = row[column]

            if pd.notna(preference):
                preferred_recruiter = lookup[preference]
                recruiter.preferences.add(preferred_recruiter)


def load_separations(filename, lookup):
    
    df = pd.read_csv(filename)

    for _, row in df.iterrows():

        recruiter1 = lookup[row["username1"]]
        recruiter2 = lookup[row["username2"]]

        recruiter1.separate_from.add(recruiter2)
        recruiter2.separate_from.add(recruiter1)