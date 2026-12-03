Normalization
User
U.1
Username
Password (stored as a salted hash)

Username ⇒ Password
U.2
Sender
Receiver
Status (requesting, accepted, rejected, removed)
timestamp (of the last status change, for the 5-minute cooldown)

Sender, Receiver ⇒ Status, timestamp

Stock
Symbol
timestamp
open
close
high
low
volume

Symbol, timestamp ⇒ open, close, high, low, volume

Portfolio
P.1
username
portfolio_id
name
cash

Portfolio_id, username ⇒ name, cash
P.2
username
portfolio_id (empty for a stock list)
holding_id
character (holder = a portfolio's holdings, owner = stock list creator, viewer = friend it is shared with)

Username, holding_id ⇒ portfolio_id, character
P.3
holding_id
symbol
number of shares

Holding_id, symbol ⇒ number of shares
P.4
holding_id
stock symbol
Transaction id (for buying or selling)
number of shares
timestamp
nature of transaction (buy, sell, deposit, withdraw, transfer)
amount (cash moved; stock symbol and number of shares are empty for cash transactions)

transaction_id ⇒ holding_id, stock_symbol, number of shares, timestamp, nature of transaction, amount
P.5
holding_id
name
is_public

Holding_id ⇒ name, is_public

Review
review ID
author (of the review)
holding_ID
content (at most 4000 characters; deleted with its holding)

review_id ⇒ author, holding_id, content
author, holding_id ⇒ review_id (one review per user per list)

Statistics cache
holding_id
start date
end date
statistics (COV, Beta, covariance/correlation matrix)
computed at

Holding_id, start date, end date ⇒ statistics, computed at

Queries

get portfolios
portfolio_list = πportfolio(σuser = current_user(P.1))

to get stock holdings (for displaying)
stock_list = πsymbol, number_of_shares(σholding_id = required_holdingId(P.3))

to get the holding_id list
holding_list = πholding_id(σuser = current_user, character = holder OR owner (P.2))

get the timestamps & the number of shares
transaction_history = πtimestamps, num_of_shares, symbol, nature_of_transaction(holding_list ⋈ P.4)

get the list of transaction history with stock price
transaction_history_with_stock_price = πtimestamps, num_of_shares, symbol, open, close, nature_of_transaction(transaction_history ⋈ stock)

get visibility of a holding list to a user
visible = πcharacter(σholding_id = required_holdingId, user = current_user (P.2))

getting stocks bought
stock_bought = πsymbol(σnature_of_transaction = buy (P.4))

view friend requests
status = πsender(σreceiver = current_user, status = requesting (U.2))
status = πstatus(σsender = current_user, receiver = required_user (U.2))
