Overview
The application consists of some pages. For example login page, home page, portfolio page, friend list page, etc. Each page should have a ‘back’ command/button to go to the previous page, and a list of buttons to do the features required in the project document.

We need to choose a frontend framework for the UI, or maybe just have it be menus in a terminal. We will go with Textual for a terminal UI in python.

For the backend, we will have the database setup as in the project document on a VM in GCP. Then we use the same language for the frontend + a postgresql driver.

We can track our work in a github repository.
Application Workflows
Initialization
The first page the user should see is two text fields, username and password, alongside login and register buttons. The user should enter their credentials, and then press register to create their account, and then login to enter their account. There should be some validation to determine if the account is valid, already exists, password is correct etc.
Home Page
In the home page, the user should see the following things
Their username
A button to go to their portfolios page
A button to go to their stock lists page
A button to go to their friends page
(optional) a chart that shows the overview of their portfolios’ performance overall, i.e. current value and other aspects
A button to check stocks available and their history
Portfolios Page
This page will list all the portfolios contained by the user. They should have 1 portfolio by default. The page will consist of a list of portfolio elements, and in each element there should be
Portfolio ID / Name
Cash amount in portfolio
Current value of portfolio (sum of present market values of the holdings)
Portfolio statistics i.e. volatility and covariance of stocks
List of stock holdings in portfolio + number of shares + present market value
You can click the stock holding in order to view the performance of the stock throughout the timestamps. You should also be able to see a prediction of it’s future values, based on past performance.
A button to add cash to the portfolio, or withdraw cash
Also, there should be a button to add a new portfolio for the user.
Transaction Page
This page should list the transactions done for a particular portfolio. It should consist of:
The cash amount for the portfolio
A component where you can select a stock name, some number of shares, and buy or sell them. There should be validation based on if you have enough money to buy, or if you actually have the stocks to sell them. After buying, the cash amount in the portfolio and the list of transactions should be updated appropriately.
A list of transactions that have been done in this portfolio.
Stock Lists Page
TODO: add review features, commenting, visibility etc. to this section
This page will list all the stock lists contained by the user. They should have 0 stock lists by default. The page will consist of a list of stock lists, and in each element there should be:
Stock List ID / Name
Stock list statistics i.e. same as portfolio statistics
A list of stock holdings + number of shares + present market value
You can click the stock holding in order to view the performance of the stock throughout the timestamps. You should also be able to see a prediction of it’s future values, based on past performance.

Friends Page
In this page, you should be able to
See your friends’ usernames
Beside their username, should be a button to remove them as a friend
Beside their username, should be a button to share a stock list with them.
Click on friends’ usernames to go to a page where you can see stock lists they have shared with you. In these stock lists, you should be able to make a review.
View incoming friend requests, and reject/accept them
View outgoing friend requests that haven’t been accepted yet
A button to Add Friends. This should fail if done within 5 minutes or so (?) of the recipient removing the user as a friend, or rejecting their friend request
Stocks History Page
Lists available stocks by name, and you can click on each name to see their history based on timestamps
A button to add new stock data
