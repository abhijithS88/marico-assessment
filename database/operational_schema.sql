-- Operational tables written by the agent backend.
-- Master-data tables come from db/seed.sql (Excel). reset.sh drops and recreates these.
USE marico;
SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS Tool_Call_Log, Market_Insights, DNC_Requests, Escalations,
    Complaints, Callbacks, Order_Lines, Orders, Cart_Items, Calls;
SET FOREIGN_KEY_CHECKS = 1;

-- One row per conversation. Call_ID is the voice platform's interaction id.
CREATE TABLE Calls (
    Call_ID            VARCHAR(128) NOT NULL PRIMARY KEY,
    Retailer_ID        VARCHAR(10)  NOT NULL,
    Distributor_ID     VARCHAR(10)  NOT NULL,
    Language           VARCHAR(30),
    Status             ENUM('in_progress','ended') NOT NULL DEFAULT 'in_progress',
    Identity_Verified  BOOLEAN      NOT NULL DEFAULT FALSE,
    -- Set by read_back; confirm_order only succeeds if the cart still hashes to this.
    Readback_Hash      CHAR(64),
    Readback_At        DATETIME,
    Outcome            ENUM('order_placed','callback','no_order','not_interested',
                            'escalated','dnc','wrong_person','dropped'),
    Started_At         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    Ended_At           DATETIME,
    End_Payload        JSON,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID),
    INDEX idx_calls_retailer (Retailer_ID, Started_At)
) ENGINE=InnoDB;

-- Working cart for an in-progress call. Quantities are in selling units.
CREATE TABLE Cart_Items (
    Call_ID         VARCHAR(128) NOT NULL,
    SKU_ID          VARCHAR(10)  NOT NULL,
    Quantity_Units  INT          NOT NULL CHECK (Quantity_Units > 0),
    Updated_At      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (Call_ID, SKU_ID),
    FOREIGN KEY (Call_ID) REFERENCES Calls(Call_ID) ON DELETE CASCADE,
    FOREIGN KEY (SKU_ID)  REFERENCES Product_Master(SKU_ID)
) ENGINE=InnoDB;

-- Confirmed orders: the record sent to the distributor's order system.
CREATE TABLE Orders (
    Order_ID             VARCHAR(30)   NOT NULL PRIMARY KEY,
    Call_ID              VARCHAR(128)  NOT NULL UNIQUE,
    Retailer_ID          VARCHAR(10)   NOT NULL,
    Distributor_ID       VARCHAR(10)   NOT NULL,
    Order_Value_INR      DECIMAL(12,2) NOT NULL,
    Confirmation_Status  ENUM('Confirmed') NOT NULL DEFAULT 'Confirmed',
    Distributor_Status   ENUM('Pending','Sent','Acknowledged','Failed') NOT NULL DEFAULT 'Pending',
    Created_At           DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    Order_JSON           JSON          NOT NULL,
    FOREIGN KEY (Call_ID)     REFERENCES Calls(Call_ID),
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

CREATE TABLE Order_Lines (
    Order_ID        VARCHAR(30)   NOT NULL,
    SKU_ID          VARCHAR(10)   NOT NULL,
    Quantity_Units  INT           NOT NULL CHECK (Quantity_Units > 0),
    Unit_Price_INR  DECIMAL(10,2) NOT NULL,
    Line_Value_INR  DECIMAL(12,2) NOT NULL,
    PRIMARY KEY (Order_ID, SKU_ID),
    FOREIGN KEY (Order_ID) REFERENCES Orders(Order_ID) ON DELETE CASCADE,
    FOREIGN KEY (SKU_ID)   REFERENCES Product_Master(SKU_ID)
) ENGINE=InnoDB;

CREATE TABLE Callbacks (
    Callback_ID     INT AUTO_INCREMENT PRIMARY KEY,
    Retailer_ID     VARCHAR(10)  NOT NULL,
    Call_ID         VARCHAR(128),
    Requested_At    DATETIME,             -- resolved time, if the retailer gave one
    Requested_Text  VARCHAR(200),         -- what they actually said ("after 5 PM")
    Reason          VARCHAR(200),
    Status          ENUM('Open','Done','Cancelled') NOT NULL DEFAULT 'Open',
    Created_At      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

CREATE TABLE Complaints (
    Complaint_ID  INT AUTO_INCREMENT PRIMARY KEY,
    Retailer_ID   VARCHAR(10)  NOT NULL,
    Call_ID       VARCHAR(128),
    Category      ENUM('wrong_quantity','wrong_item','damaged','late_delivery',
                       'pricing','other') NOT NULL DEFAULT 'other',
    Description   TEXT         NOT NULL,
    Status        ENUM('Open','Resolved') NOT NULL DEFAULT 'Open',
    Created_At    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

CREATE TABLE Escalations (
    Escalation_ID  INT AUTO_INCREMENT PRIMARY KEY,
    Retailer_ID    VARCHAR(10)  NOT NULL,
    Call_ID        VARCHAR(128),
    Reason         VARCHAR(300) NOT NULL,
    Status         ENUM('Open','Assigned','Closed') NOT NULL DEFAULT 'Open',
    Created_At     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

-- Audit trail; the live flag is Retailer_Preferences.Do_Not_Call_Flag.
CREATE TABLE DNC_Requests (
    DNC_ID       INT AUTO_INCREMENT PRIMARY KEY,
    Retailer_ID  VARCHAR(10)  NOT NULL,
    Call_ID      VARCHAR(128),
    Note         VARCHAR(300),
    Created_At   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

CREATE TABLE Market_Insights (
    Insight_ID    INT AUTO_INCREMENT PRIMARY KEY,
    Retailer_ID   VARCHAR(10)  NOT NULL,
    Call_ID       VARCHAR(128),
    Insight_Type  ENUM('competitor_promotion','competitor_pricing','demand_signal',
                       'product_feedback','other') NOT NULL DEFAULT 'other',
    Brand         VARCHAR(50),
    Details       TEXT         NOT NULL,
    Created_At    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (Retailer_ID) REFERENCES Retailer_Master(Retailer_ID)
) ENGINE=InnoDB;

-- Raw request/response for every tool call and hook. We don't yet know the exact
-- payload shape the voice platform sends, so keep everything for debugging.
CREATE TABLE Tool_Call_Log (
    Log_ID       BIGINT AUTO_INCREMENT PRIMARY KEY,
    Endpoint     VARCHAR(60)  NOT NULL,
    Call_ID      VARCHAR(128),
    Request      JSON,
    Response     JSON,
    HTTP_Status  INT,
    Created_At   DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    INDEX idx_log_call (Call_ID)
) ENGINE=InnoDB;
