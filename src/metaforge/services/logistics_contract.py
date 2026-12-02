"""Storage and native-input contracts for the vehicle module."""


def ensure_order_indexes(collection):
    # Different saved plans can contain the same customer on the same date.
    # Install the replacement before removing the legacy global constraint.
    collection.create_index([('shared_program_id',1),('day',1),('cust_id',1)],unique=True,name='delivery_program_customer')
    for name,definition in collection.index_information().items():
        if definition.get('unique') and definition.get('key')==[('day',1),('cust_id',1)]:
            collection.drop_index(name)
