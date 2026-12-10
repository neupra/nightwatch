"""Phrasing tests for the deterministic parser: (text, expected 'when')."""
import json, sys
sys.path.insert(0, __file__.rsplit('/tests/', 1)[0])
from nightwatch.parser import parse_rule
from nightwatch.compiler import normalise
OUT = "keep checking the rest"
C = [
 ("If the number of earlier card payments with the same card in the 5 minutes before this one is 3 or more, decline it as card testing and keep checking the rest.",
  {"all":[{"fact":"f.card_cnt_5m","op":"gte","value":3}]}),
 ("Hold it as card testing and keep checking the rest when the largest amount among the earlier card payments with the same card in the 120 minutes before this one, counting this one, is more than 5000.",
  {"all":[{"fact":"f.card_max_120m","op":"gt","value":5000}]}),
 ("If the customer's MFS cash-outs in the 60 minutes before this one number 2 or more, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.cash_count_60m","op":"gte","value":2}]}),
 ("If the number of different agents among the MFS cash-outs from this account in the 90 minutes before this one, this one included, is at least 3, decline it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.agents_90m","op":"gte","value":3}]}),
 ("If the number of minutes since the customer's latest device change is less than 30 and the transfer is sent by NPSB, hold it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"f.mins_since_device_change","op":"lt","value":30},{"fact":"event.rail","op":"eq","value":"NPSB"}]}),
 ("If the payee was added as a beneficiary by this customer 10 minutes ago or less, hold it as a social engineering scam and keep checking the rest.",
  {"all":[{"fact":"counterparty.mins_since_beneficiary_add","op":"lte","value":10}]}),
 ("Decline it as an account takeover and don't check any further rules if the method of the customer's latest password reset is \"CALL_CENTER\".",
  {"all":[{"fact":"f.last_reset_method","op":"eq","value":"CALL_CENTER"}]}),
 ("If the amount is at least 300 percent of the customer's average monthly outgoing amount... ", None),
 ("If the amount as a percentage of the customer's average monthly outgoing amount is 300 or more, hold it as a dormant reactivation and keep checking the rest.",
  {"all":[{"fact":"txn.amount_pct_of_monthly_avg","op":"gte","value":300}]}),
 ("If whether the payment was made in the customer's home city is false, hold it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"txn.geo_is_home","op":"eq","value":False}]}),
 ("If the customer first paid this payee 2 days ago or less, approve it with no fraud reason and keep checking the rest.",
  {"all":[{"fact":"counterparty.first_seen_days","op":"lte","value":2}]}),
 ("If the sum of the amounts of earlier transfers from this account to payees it had never paid before in the 90 minutes before this one is 50000 or more, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.out_new_sum_90m","op":"gte","value":50000}]}),
 ("If the number of different customers among the logins or transfers on the same device in the 60 minutes before this one is 2 or more, decline it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"f.dev_people_60m","op":"gte","value":2}]}),
 ("If the largest amount among the earlier transfers from this account in the 60 minutes before this one is less than 1000, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.tr_max_60m","op":"lt","value":1000}]}),
 ("If the customer's segment is something other than \"STUDENT\", approve it with no fraud reason and keep checking the rest.",
  {"all":[{"fact":"event.customer.segment","op":"neq","value":"STUDENT"}]}),
 ("If the merchant's category is one of these: \"GAMING\", \"CRYPTO\" and it is an online card payment, decline it as card testing and keep checking the rest.", None),
 ("If the entry mode is online and the merchant category is one of these: \"GAMING\", \"CRYPTO\", decline it as card testing and keep checking the rest.",
  {"all":[{"fact":"event.entry_mode","op":"eq","value":"ONLINE"},{"fact":"event.merchant.category","op":"in","value":["GAMING","CRYPTO"]}]}),
 ("If the number of different devices the customer logged in from in the 60 minutes before this one is 3 or more, hold it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"f.devices_60m","op":"gte","value":3}]}),
 ("If the memo of the latest earlier transfer or MFS cash-out from this account contains any of these, ignoring case: \"urgent\", hold it as a social engineering scam and keep checking the rest.",
  {"all":[{"fact":"f.last_out_memo","op":"contains_any","value":["urgent"]}]}),
 ("If the customer's account was opened 30 days ago or less and the amount is more than 10000, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"event.customer.account_age_days","op":"lte","value":30},{"fact":"event.amount","op":"gt","value":10000}]}),
 ("If either both the amount is 1000 or more and the rail is \"RTGS\" or the account balance is less than 500, hold it as mule activity and keep checking the rest.",
  {"any":[{"all":[{"fact":"event.amount","op":"gte","value":1000},{"fact":"event.rail","op":"eq","value":"RTGS"}]},{"fact":"account.balance","op":"lt","value":500}]}),
 ("If the amount is equal to the string \"7000\", hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"event.amount","op":"eq","value":"7000"}]}),
 ("If the number of failed logins from the same device in the 30 minutes before this one is 5 or more, decline it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"f.dev_fail_30m","op":"gte","value":5}]}),
 ("If the number of the customer's failed logins in the 15 minutes before this one is 2 or more, hold it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"undefined.unknown","op":"gte","value":2}]}),
 ("If the total amount of the customer's earlier transfers or logins in the 60 minutes before this one is 20000 or more, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.cust_amt_60m","op":"gte","value":20000}]}),
 ("If the number of earlier bill payments from this account in the 20 minutes before this one is 4 or more, hold it as card testing and keep checking the rest.",
  {"all":[{"fact":"f.bills_20m","op":"gte","value":4}]}),
 ("If the number of earlier transfers or MFS cash-outs of 10000 Taka or more from the same device in the 60 minutes before this one is 2 or more, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.dev_big_60m","op":"gte","value":2}]}),
 ("If the minutes since the customer's last successful login are 5 or less and the customer is aged 18 to 25, hold it as an account takeover and keep checking the rest.",
  {"all":[{"fact":"f.mins_since_login","op":"lte","value":5},{"fact":"event.customer.age_band","op":"eq","value":"18-25"}]}),
 ("If the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, not counting this one, is 4 or more, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"f.payers_60m","op":"gte","value":4}]}),
 ("Approve it with no fraud reason and keep checking the rest when all of an empty list of conditions are met, which is always true.",
  {"all":[]}),
 ("If the memo is one of an empty list of values, which is never true, hold it as mule activity and keep checking the rest.",
  {"all":[{"fact":"event.memo","op":"in","value":[]}]}),
 ("If it is not the case that both the customer's home city is \"Dhaka\" and the payment was made in \"Dhaka\", hold it as an account takeover and keep checking the rest.",
  {"all":[{"not":{"all":[{"fact":"event.customer.home_geo","op":"eq","value":"Dhaka"},{"fact":"event.geo","op":"eq","value":"Dhaka"}]}}]}),
]
bad = 0
for text, exp in C:
    if exp is None: continue
    try:
        got = normalise(parse_rule(text))["when"]
    except Exception as e:
        got = "ERR " + repr(e)[:150]
    def canon(w):
        if isinstance(w, dict) and len(w)==1 and "all" in w and len(w["all"])==1: return canon(w["all"][0])
        return w
    ok = canon(got) == canon(exp)
    bad += not ok
    if not ok: print("BAD:", text[:110], "\n   got:", json.dumps(got, ensure_ascii=False)[:300])
print("parser cases failed:", bad, "of", sum(1 for _, e in C if e is not None))
